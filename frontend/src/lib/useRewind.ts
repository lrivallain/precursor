import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { TIMING } from "./constants";
import { rewindStore, useRewindState, type PendingRewind } from "./rewindStore";
import { rewindCut, type RewindMode } from "./timeline";
import type { Message, TurnIndexItem } from "./types";

export interface RewindPreview {
  /** 0-based index of the turn the rewind was asked on. */
  index: number;
  mode: RewindMode;
  fromId: number;
  droppedTurns: number;
}

export type { PendingRewind };

export interface UseRewindOptions {
  /**
   * The owning conversation (`kind:id`): its copies share the pending rewind.
   * Leaving it in the last copy commits a queued rewind.
   */
  resetKey: string;
  rewind: (fromMessageId: number, throughMessageId: number) => Promise<unknown>;
  setPersisted: Dispatch<SetStateAction<Message[]>>;
  persistedRef: MutableRefObject<Message[]>;
  /** The composer draft, to hand an edited prompt back to the user. */
  draft: string;
  setDraft: (text: string) => void;
  /** A reply is generating: rewinding is refused server-side meanwhile. */
  streaming: boolean;
  /** Run after a rewind lands so the transcript and sidebar resync. */
  onSettled: () => void;
  onError: (message: string) => void;
}

export interface RewindController {
  /** The cut awaiting confirmation; rows from `fromId` on render as doomed. */
  preview: RewindPreview | null;
  /** A confirmed cut inside its undo grace window. */
  pending: PendingRewind | null;
  /** Ids hidden by a pending rewind (inclusive range), or null. */
  hidden: { fromId: number; throughId: number } | null;
  start: (turns: readonly TurnIndexItem[], index: number, mode: RewindMode) => void;
  cancel: () => void;
  confirm: () => void;
  undo: () => void;
  /**
   * Commit a pending rewind now, or wait for one already committing. Resolves
   * false when it failed: a new prompt must not land on the un-rewound history.
   */
  flush: () => Promise<boolean>;
  /** Whether `mode` can be offered on turn `index`; absent means every turn can. */
  canRewind?: (index: number, mode: RewindMode) => boolean;
  /** Confirming is final: no undo grace (agent sessions, where the SDK can't undo). */
  irreversible?: boolean;
  /** A confirmed rewind is being applied. */
  busy?: boolean;
  /** File restore offered with the previewed cut (agent sessions); absent elsewhere. */
  files?: RewindFiles | null;
  /** What the last rewind did, shown until dismissed or the next rewind. */
  notice?: RewindNotice | null;
  dismissNotice?: () => void;
}

export interface RewindFileChange {
  path: string;
  change_type: string;
  lines_added: number;
  lines_removed: number;
}

export interface RewindFiles {
  /** The files the cut could restore are being looked up. */
  loading: boolean;
  /** Why file restore isn't offered for this cut, or null when it is (or still loading). */
  unavailable: string | null;
  files: RewindFileChange[];
  /** Restore them along with the conversation. Opt-in for every rewind. */
  restore: boolean;
  setRestore: (on: boolean) => void;
}

export interface RewindNotice {
  text: string;
  /** Longer detail (e.g. the skipped files), shown as a tooltip. */
  detail?: string;
}

/** Whether `rewind` offers `mode` on turn `index` of `count`. */
export function rewindOffered(
  rewind: RewindController,
  index: number,
  count: number,
  mode: RewindMode,
): boolean {
  if (mode === "rewind" && index >= count - 1) return false;
  return rewind.canRewind ? rewind.canRewind(index, mode) : true;
}

/** Whether a persisted row falls inside a rewind's cut. */
export function inCut(id: number, cut: { fromId: number; throughId: number } | null): boolean {
  return cut !== null && id >= cut.fromId && id <= cut.throughId;
}

/**
 * Return a conversation to an earlier turn. A rewind goes preview → confirm →
 * undo grace → commit, like a message delete: confirmed rows are hidden at once
 * and only deleted server-side once the grace window passes, or as soon as the
 * user sends a new prompt (which must land after the cut, not inside it). The
 * preview is this copy's; the confirmed cut belongs to the conversation
 * (`rewindStore`), so every copy hides it and a send from any copy flushes it.
 */
export function useRewind({
  resetKey: key,
  rewind,
  setPersisted,
  persistedRef,
  draft,
  setDraft,
  streaming,
  onSettled,
  onError,
}: UseRewindOptions): RewindController {
  const [preview, setPreview] = useState<RewindPreview | null>(null);
  const { phase, pending, hidden, committed } = useRewindState(key);
  const rewindRef = useRef(rewind);
  rewindRef.current = rewind;
  // The commit may run after this copy unmounts: read its callbacks late.
  const effectsRef = useRef({ onSettled, onError });
  effectsRef.current = { onSettled, onError };

  useEffect(() => {
    const release = rewindStore.retain(key);
    return () => {
      setPreview(null);
      release();
    };
  }, [key]);

  // A cut committed from any copy leaves every copy's loaded rows, before the
  // un-hidden rows can paint (the sibling refetch comes later).
  const appliedSeq = useRef(committed?.seq ?? 0);
  useLayoutEffect(() => {
    if (!committed || committed.seq === appliedSeq.current) return;
    appliedSeq.current = committed.seq;
    setPersisted((prev) => prev.filter((m) => !inCut(m.id, committed)));
  }, [committed, setPersisted]);

  // A reply that starts mid-preview (e.g. a scheduled run) changes the tail
  // the preview was computed on.
  useEffect(() => {
    if (streaming) setPreview(null);
  }, [streaming]);

  function apply(cut: PendingRewind): () => Promise<boolean> {
    return async () => {
      const fx = effectsRef.current;
      try {
        // Rows stay hidden until the server has dropped them, so nothing that
        // refetches on the transcript change can read the pre-rewind state.
        await rewindRef.current(cut.fromId, cut.throughId);
        fx.onSettled();
        return true;
      } catch (err) {
        // Nothing was deleted: un-hiding the rows restores the transcript.
        fx.onError(`Rewind failed: ${(err as Error).message}`);
        return false;
      }
    };
  }

  function start(turns: readonly TurnIndexItem[], index: number, mode: RewindMode): void {
    if (streaming || rewindStore.state(key).phase !== "idle") return;
    const cut = rewindCut(turns, index, mode);
    if (!cut) return;
    setPreview({ index, mode, ...cut });
  }

  function confirm(): void {
    if (!preview || streaming || rewindStore.state(key).phase !== "idle") return;
    setPreview(null);
    let edit = null;
    if (preview.mode === "edit") {
      const prompt = persistedRef.current.find((m) => m.id === preview.fromId)?.content ?? "";
      edit = { before: draft, prefill: prompt };
      setDraft(prompt);
    }
    const throughId = persistedRef.current.reduce((max, m) => Math.max(max, m.id), 0);
    const cut: PendingRewind = {
      fromId: preview.fromId,
      throughId,
      droppedTurns: preview.droppedTurns,
      mode: preview.mode,
      expiresAt: Date.now() + TIMING.UNDO_REWIND_MS,
    };
    rewindStore.queue(key, cut, apply(cut), TIMING.UNDO_REWIND_MS, edit);
  }

  function undo(): void {
    // Only put the old draft back if the user hasn't started editing the prompt.
    const edit = rewindStore.undo(key);
    if (edit && draft === edit.prefill) setDraft(edit.before);
  }

  return {
    preview,
    pending,
    hidden,
    start,
    cancel: () => setPreview(null),
    confirm,
    undo,
    flush: () => rewindStore.commit(key),
    busy: phase === "committing",
  };
}
