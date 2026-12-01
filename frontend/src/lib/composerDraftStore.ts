import { useSyncExternalStore, type Dispatch, type SetStateAction } from "react";
import { VersionedStore } from "./externalStore";
import type { Attachment } from "./types";

/**
 * What a conversation's composer holds before it is sent: the typed text and
 * the uploaded attachments not yet bound to a message, with the uploads still
 * on their way. Entries are replaced, never mutated, so a copy can subscribe
 * to its own conversation's entry and skip re-rendering for the others.
 */
export interface ComposerDraft {
  text: string;
  attachments: Attachment[];
  uploading: number;
  error: string | null;
}

export const EMPTY_DRAFT: ComposerDraft = Object.freeze({
  text: "",
  attachments: [],
  uploading: 0,
  error: null,
});

interface Entry {
  draft: ComposerDraft;
  /** Mounted copies of the conversation (panes side by side). */
  copies: number;
  /** Uploads in progress, by id: a copy remounted on the key starts afresh. */
  uploads: Set<symbol>;
  /** Bumped each time the key is opened afresh, so late results find their own draft. */
  generation: number;
}

/** One upload in progress, bound to the draft generation it started in. */
export interface DraftUpload {
  /** Add the uploaded attachment; false when its draft is gone (delete it). */
  add: (attachment: Attachment) => boolean;
  fail: (error: string) => void;
  /** Stop counting it as in progress (once). */
  settle: () => void;
}

/**
 * The composer draft per conversation (`kind:id`), shared by every copy shown
 * at once (#548): both read and write the same text and attachments live,
 * and a send or a removal in one applies to all. The entry lives while a copy
 * is mounted; when the last one goes, its unsent attachments are handed back
 * to be deleted and the text is dropped, as a single panel always did.
 * Pure state: callers do the API calls.
 */
export class ComposerDraftStore extends VersionedStore {
  private readonly entries = new Map<string, Entry>();
  private generations = 0;

  /** The draft of `key` (a stable reference until it changes). */
  draft(key: string): ComposerDraft {
    return this.entries.get(key)?.draft ?? EMPTY_DRAFT;
  }

  copies(key: string): number {
    return this.entries.get(key)?.copies ?? 0;
  }

  /**
   * Run `wait` (e.g. flushing a pending rewind before a send), then tell
   * whether it succeeded and `key` still holds the same draft. When the last
   * copy closed meanwhile, the draft the caller read was discarded with it: a
   * reopened conversation's fresh draft must not be cleared or sent for it.
   */
  async sameDraftAfter(key: string, wait: () => Promise<boolean>): Promise<boolean> {
    const generation = this.entries.get(key)?.generation;
    const ok = await wait();
    return ok && generation != null && this.entries.get(key)?.generation === generation;
  }

  /**
   * Count one more mounted copy of `key`. The release returns the unsent
   * attachments to delete when it was the last copy, otherwise none.
   */
  retain(key: string): () => Attachment[] {
    const entry = this.entries.get(key);
    if (entry) entry.copies++;
    else {
      const generation = ++this.generations;
      this.entries.set(key, { draft: EMPTY_DRAFT, copies: 1, uploads: new Set(), generation });
    }
    let released = false;
    return () => {
      if (released) return [];
      released = true;
      const current = this.entries.get(key);
      if (!current) return [];
      if (--current.copies > 0) return [];
      this.entries.delete(key);
      if (current.draft !== EMPTY_DRAFT) this.notify();
      return [...current.draft.attachments];
    };
  }

  setText(key: string, action: SetStateAction<string>): void {
    const prev = this.draft(key).text;
    const text = typeof action === "function" ? action(prev) : action;
    this.update(key, (d) => (d.text === text ? d : { ...d, text }));
  }

  /**
   * Add an uploaded attachment. Returns false when no copy is mounted any
   * more: the caller deletes the upload, which nothing can send now.
   */
  addAttachment(key: string, attachment: Attachment): boolean {
    if (!this.entries.has(key)) return false;
    this.update(key, (d) => ({ ...d, attachments: [...d.attachments, attachment] }));
    return true;
  }

  /** Drop one attachment; returns whether it was there. */
  removeAttachment(key: string, id: number): boolean {
    const found = this.draft(key).attachments.some((a) => a.id === id);
    if (found) {
      this.update(key, (d) => ({ ...d, attachments: d.attachments.filter((a) => a.id !== id) }));
    }
    return found;
  }

  /** Hand the attachments to a send and clear them in every copy. */
  takeAttachments(key: string): Attachment[] {
    const taken = [...this.draft(key).attachments];
    if (taken.length > 0) this.update(key, (d) => ({ ...d, attachments: [] }));
    return taken;
  }

  /**
   * Clear what a send consumed, in every copy: the text, and the attachments
   * when they go with it (returned). The sender writes here directly rather
   * than through its own leased setter, which ended if its pane closed while
   * the send waited and another copy stays open.
   */
  takeSent(key: string, { attachments }: { attachments: boolean }): Attachment[] {
    this.setText(key, "");
    return attachments ? this.takeAttachments(key) : [];
  }

  /**
   * Count an upload in progress until the returned `settle` runs. Settling is
   * tied to the entry it started in: after a remount on the same key it
   * leaves the new copy's uploads alone.
   */
  startUpload(key: string): DraftUpload {
    const entry = this.entries.get(key);
    const live = () => entry != null && this.entries.get(key)?.generation === entry.generation;
    if (!entry) return { add: () => false, fail: () => {}, settle: () => {} };
    const id = Symbol("upload");
    entry.uploads.add(id);
    this.syncUploads(key, entry);
    return {
      add: (attachment) => live() && this.addAttachment(key, attachment),
      fail: (error) => {
        if (live()) this.setError(key, error);
      },
      settle: () => {
        if (entry.uploads.delete(id) && live()) this.syncUploads(key, entry);
      },
    };
  }

  private syncUploads(key: string, entry: Entry): void {
    const uploading = entry.uploads.size;
    this.update(key, (d) => (d.uploading === uploading ? d : { ...d, uploading }));
  }

  setError(key: string, error: string | null): void {
    this.update(key, (d) => (d.error === error ? d : { ...d, error }));
  }

  private update(key: string, change: (d: ComposerDraft) => ComposerDraft): void {
    // No copy mounted (an upload or a dictation chunk settling after the last
    // one left): nothing can show or send it, so the write is dropped rather
    // than left behind as stale text for the next open.
    const entry = this.entries.get(key);
    if (!entry) return;
    const next = change(entry.draft);
    if (next === entry.draft) return;
    entry.draft = next;
    this.notify();
  }
}

export const composerDraftStore = new ComposerDraftStore();

/** The draft of `key`, re-rendering only when that conversation's draft changes. */
export function useComposerDraft(key: string | null, store = composerDraftStore): ComposerDraft {
  const read = () => (key == null ? EMPTY_DRAFT : store.draft(key));
  return useSyncExternalStore(store.subscribe, read, read);
}

/** Held by one mounted copy for one conversation; ended when it unmounts or switches. */
export interface DraftLease {
  live: boolean;
}

/**
 * The text setter one copy hands out for `key`. It does nothing once the copy's
 * lease ends, so a late callback it started (a "Refine with AI" reply, a
 * dictation chunk) can't overwrite the draft another copy still shows.
 */
export function leasedTextSetter(
  store: ComposerDraftStore,
  key: string,
  lease: DraftLease,
): Dispatch<SetStateAction<string>> {
  return (action) => {
    if (lease.live) store.setText(key, action);
  };
}
