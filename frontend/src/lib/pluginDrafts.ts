/**
 * The plugin settings drafts of one open Settings panel (#667).
 *
 * A plugin page built on `usePluginSettings` keeps its draft here instead of in
 * its own state while the panel is open, so the footer's Save writes it along
 * with core's settings, the unsaved-changes check counts it, and the draft
 * survives switching tabs the way a core tab's does. The panel creates one
 * store per opening; nothing outlives the panel.
 */

import { apiErrorMessage } from "./api";
import { VersionedStore } from "./externalStore";

export type PluginValues = Record<string, unknown>;

export interface PluginDraft {
  /** The settings page's label, used to name a save error in the footer. */
  label: string;
  value: PluginValues;
  /** `value` as last loaded or saved, serialised. */
  saved: string;
  saving: boolean;
  /** A load error, or the error of a save the page started with `save()`. */
  error: string | null;
  /** False when the load failed and `value` holds the defaults. */
  loaded: boolean;
}

export type PutPluginSettings = (id: string, values: PluginValues) => Promise<unknown>;

export function isDraftDirty(draft: PluginDraft): boolean {
  return JSON.stringify(draft.value) !== draft.saved;
}

/**
 * Whether a page should (re)load its settings: nothing is held yet, or the
 * last load failed and the user hasn't edited the defaults since.
 */
export function needsLoad(draft: PluginDraft | undefined): boolean {
  return !draft || (!draft.loaded && !isDraftDirty(draft));
}

/** A plugin's save error as the footer shows it, named after its page. */
export function namedSaveError(label: string, message: string): string {
  return `${label}: ${message}`;
}

/** Core's save error and the plugins', one per line; `null` when all saved. */
export function joinSaveErrors(core: string | null, plugins: readonly string[]): string | null {
  const all = core === null ? [...plugins] : [core, ...plugins];
  return all.length > 0 ? all.join("\n") : null;
}

export class PluginDrafts extends VersionedStore {
  private readonly drafts = new Map<string, PluginDraft>();
  /** The last save queued per plugin, while one is pending (see `send`). */
  private readonly queues = new Map<string, Promise<string | null>>();

  constructor(private readonly put: PutPluginSettings) {
    super();
  }

  get(id: string): PluginDraft | undefined {
    return this.drafts.get(id);
  }

  /** Record a page's loaded settings, unless a draft worth keeping is held (see `needsLoad`). */
  adopt(id: string, label: string, value: PluginValues, error: string | null = null): void {
    if (!needsLoad(this.drafts.get(id))) return;
    const saved = JSON.stringify(value);
    this.drafts.set(id, { label, value, saved, saving: false, error, loaded: error === null });
    this.notify();
  }

  /** `label` follows the page's current one, which a plugin may change at runtime. */
  edit(id: string, value: PluginValues, label?: string): void {
    this.update(id, label === undefined ? { value } : { value, label });
  }

  /**
   * Drop a plugin's draft, edits included: its page failed, so they can be
   * neither seen nor fixed and must not keep the panel dirty (#672). The next
   * mount of the page loads its settings again.
   */
  discard(id: string): void {
    if (this.drafts.delete(id)) this.notify();
  }

  /** Whether any held draft differs from what was last loaded or saved. */
  anyDirty(): boolean {
    return [...this.drafts.values()].some(isDraftDirty);
  }

  /** The page's own Save: its error shows on the page, as before. */
  async saveOne(id: string): Promise<void> {
    const error = await this.send(id);
    this.update(id, { error });
  }

  /**
   * The footer's Save: every changed draft, and every draft with a save still
   * pending (its value may have changed back meanwhile); returns the errors, named.
   */
  async saveAll(): Promise<string[]> {
    const ids = [...this.drafts]
      .filter(([id, draft]) => isDraftDirty(draft) || this.queues.has(id))
      .map(([id]) => id);
    const results = await Promise.all(ids.map(async (id) => ({ id, error: await this.send(id) })));
    const errors: string[] = [];
    for (const { id, error } of results) {
      const draft = this.drafts.get(id);
      if (error === null) this.update(id, { error: null });
      else if (draft) errors.push(namedSaveError(draft.label, error));
    }
    return errors;
  }

  // Saves of one plugin run one after another, so an older PUT can never land
  // after a newer one; each sends the draft as it is when its turn comes.
  private send(id: string): Promise<string | null> {
    const queued = this.queues.get(id);
    const result = queued ? queued.then(() => this.sendNow(id)) : this.sendNow(id);
    this.queues.set(id, result);
    this.update(id, { saving: true });
    void result.then(() => {
      // Only the last queued save clears the queue and the flag.
      if (this.queues.get(id) !== result) return;
      this.queues.delete(id);
      this.update(id, { saving: false });
    });
    return result;
  }

  private async sendNow(id: string): Promise<string | null> {
    const draft = this.drafts.get(id);
    if (!draft || !isDraftDirty(draft)) return null;
    // What was sent becomes the saved state, even if the user edits meanwhile.
    const sent = draft.value;
    try {
      await this.put(id, sent);
      this.update(id, { saved: JSON.stringify(sent), loaded: true });
      return null;
    } catch (e) {
      return apiErrorMessage(e, "Failed to save settings");
    }
  }

  private update(id: string, patch: Partial<PluginDraft>): void {
    const draft = this.drafts.get(id);
    if (!draft) return;
    this.drafts.set(id, { ...draft, ...patch });
    this.notify();
  }
}
