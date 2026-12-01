import { useSyncExternalStore } from "react";
import { VersionedStore } from "./externalStore";
import type { RewindMode } from "./timeline";

export interface PendingRewind {
  fromId: number;
  /** Newest row the user saw when confirming; later rows survive the cut. */
  throughId: number;
  droppedTurns: number;
  mode: RewindMode;
  /** Epoch ms at which the rewind commits, so a countdown tracks the real timer. */
  expiresAt: number;
}

/** The draft an "edit" rewind replaced, and the prompt it put there, for undo. */
export interface RewindEdit {
  before: string;
  prefill: string;
}

/**
 * Where the conversation's rewind is: `queued` in its undo window (Undo works),
 * `committing` once the request is sent (it can no longer be cancelled, and
 * no new rewind starts until it lands), `idle` otherwise (done or none).
 */
export type RewindPhase = "idle" | "queued" | "committing";

export interface RewindState {
  phase: RewindPhase;
  /** The confirmed cut, queued or committing. */
  pending: PendingRewind | null;
  /** Ids hidden by the pending cut. */
  hidden: { fromId: number; throughId: number } | null;
  /**
   * The last cut committed, for every copy to drop from its loaded rows (a
   * count, so a copy acts on each commit once). Not kept hidden: `throughId`
   * can sit above rows that arrive later.
   */
  committed: { fromId: number; throughId: number; seq: number } | null;
}

const IDLE: RewindState = Object.freeze({ phase: "idle", pending: null, hidden: null, committed: null });

interface Entry {
  copies: number;
  state: RewindState;
  /** Applies the pending cut server-side; resolves false when it failed. */
  run: (() => Promise<boolean>) | null;
  timer: ReturnType<typeof setTimeout> | null;
  inflight: Promise<boolean> | null;
  edit: RewindEdit | null;
}

/**
 * The pending rewind per conversation (`kind:id`), shared by every copy shown
 * at once (#548): a rewind confirmed in one pane hides the cut in all of them,
 * and a send from any copy flushes that same cut first, so the new prompt
 * never lands on un-rewound history. When the last copy leaves, a queued cut
 * is committed, as a single panel always did. Pure state plus the undo timer.
 */
export class RewindStore extends VersionedStore {
  private readonly entries = new Map<string, Entry>();

  state(key: string): RewindState {
    return this.entries.get(key)?.state ?? IDLE;
  }

  /** Count one more mounted copy of `key`; the last release commits a queued cut. */
  retain(key: string): () => void {
    const entry = this.entries.get(key);
    if (entry) entry.copies++;
    else this.entries.set(key, { copies: 1, state: IDLE, run: null, timer: null, inflight: null, edit: null });
    let released = false;
    return () => {
      if (released) return;
      released = true;
      const current = this.entries.get(key);
      if (!current || --current.copies > 0) return;
      void this.commit(key).catch(() => false);
      this.entries.delete(key);
    };
  }

  /** Hide `cut` in every copy and commit it with `run` once `graceMs` pass. */
  queue(key: string, cut: PendingRewind, run: () => Promise<boolean>, graceMs: number, edit: RewindEdit | null): void {
    const entry = this.entries.get(key);
    if (!entry || entry.state.phase !== "idle") return;
    entry.run = run;
    entry.edit = edit;
    entry.timer = setTimeout(() => void this.commit(key), graceMs);
    const hidden = { fromId: cut.fromId, throughId: cut.throughId };
    this.setState(entry, { ...entry.state, phase: "queued", pending: cut, hidden });
  }

  /**
   * Commit the pending cut now, or wait for one already committing. Resolves
   * false when it failed: a new prompt must not land on the un-rewound history.
   */
  commit(key: string): Promise<boolean> {
    const entry = this.entries.get(key);
    if (!entry) return Promise.resolve(true);
    const { run, state } = entry;
    if (state.phase !== "queued" || !run || !state.pending) return entry.inflight ?? Promise.resolve(true);
    this.clearQueued(entry);
    const cut = state.pending;
    // Sent: the rows stay hidden, and Undo or a new rewind wait for the result.
    this.setState(entry, { ...state, phase: "committing" });
    const inflight = (async () => {
      let ok = false;
      try {
        ok = await run();
      } finally {
        entry.inflight = null;
        // A failure deleted nothing: un-hiding the rows restores the transcript.
        const committed = ok
          ? { fromId: cut.fromId, throughId: cut.throughId, seq: (entry.state.committed?.seq ?? 0) + 1 }
          : entry.state.committed;
        this.setState(entry, { phase: "idle", pending: null, hidden: null, committed });
      }
      return ok;
    })();
    entry.inflight = inflight;
    return inflight;
  }

  /**
   * Drop the queued cut; returns the edit it made, to give the draft back.
   * Once the cut is committing its deletion can't be called back: no-op.
   */
  undo(key: string): RewindEdit | null {
    const entry = this.entries.get(key);
    if (entry?.state.phase !== "queued") return null;
    const edit = entry.edit;
    this.clearQueued(entry);
    this.setState(entry, { ...entry.state, phase: "idle", pending: null, hidden: null });
    return edit;
  }

  private clearQueued(entry: Entry): void {
    if (entry.timer != null) clearTimeout(entry.timer);
    entry.timer = null;
    entry.run = null;
    entry.edit = null;
  }

  private setState(entry: Entry, state: RewindState): void {
    entry.state = state;
    this.notify();
  }
}

export const rewindStore = new RewindStore();

/** The rewind state of `key`, re-rendering only when it changes. */
export function useRewindState(key: string, store = rewindStore): RewindState {
  const read = () => store.state(key);
  return useSyncExternalStore(store.subscribe, read, read);
}
