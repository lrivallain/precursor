import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import type { MeetingSegment } from "./types";
import {
  azureCaptureSession,
  type CaptureSession,
  type CaptureSessionFactory,
  type CaptureSettings,
} from "./liveCaptureSession";

/** What a live view asks to record. */
export interface StartCapture extends CaptureSettings {
  /** The live (meeting) session the transcript belongs to. */
  sessionId: number;
  /**
   * Highest recording run already in the session's transcript. The capture
   * namespaces diarization labels as `<run>:<label>` (Azure re-numbers
   * speakers on every new connection), starting one above this.
   */
  lastRun: number;
  /** Shown by the indicator outside the Live view. */
  title?: string;
}

/** Something the running capture tells the view of its session. */
export type CaptureEvent =
  | { type: "segment"; sessionId: number; segment: MeetingSegment }
  /** An unsaved phrase (negative `localId`) was resent and saved as `segment`. */
  | { type: "resolved"; sessionId: number; localId: number; segment: MeetingSegment }
  | { type: "reconnect"; sessionId: number };

export const SAVE_FAILED =
  "Some phrases couldn't be saved to the transcript. Resend them once the connection is back.";

export const BUSY_ELSEWHERE =
  "Another live recording is already running. Stop it before starting a new one.";

type PersistSegment = (
  sessionId: number,
  body: { text: string; speaker_label: string | null; offset_ms: number },
) => Promise<MeetingSegment>;

/**
 * The app's one live capture (per browser tab), kept outside React.
 *
 * The microphone, the Speech SDK session and the transcript writes live here,
 * not in the Live view, so a recording keeps running when its view is hidden
 * or unmounted (another section, a background tab). Views subscribe to show
 * it; the indicator in the app banners stops it from anywhere.
 *
 * One capture at a time: capturing the same meeting audio twice would
 * duplicate every phrase, so `start` for another session is refused until the
 * running one is stopped.
 */
export class LiveCaptureStore extends VersionedStore {
  /** The session being recorded (or connecting), or null when idle. */
  sessionId: number | null = null;
  title = "";
  listening = false;
  starting = false;
  interim = "";
  /** Last error, and the session it concerns. */
  error: string | null = null;
  errorSessionId: number | null = null;

  private session: CaptureSession | null = null;
  private run = 0;
  // Highest recording run handed out per session, so a view reloaded before any
  // phrase of the current run was saved can't hand the same run out again.
  private readonly runs = new Map<number, number>();
  // Phrases whose write failed, per session, under negative local ids. Not
  // retried automatically: appending is not idempotent, and a write whose
  // response was lost may have landed.
  private readonly unsaved = new Map<number, MeetingSegment[]>();
  private localIds = 0;
  // Sessions with a resend in flight: one at a time, or a double click would
  // append the same phrases twice.
  private readonly resending = new Set<number>();
  // Bumped on every start/stop: callbacks of a superseded session are ignored.
  private generation = 0;
  private readonly listeners = new Set<(event: CaptureEvent) => void>();
  // Live views currently on screen, by session (a hidden view unmounts its effects).
  private readonly viewers = new Map<number, number>();

  constructor(
    private readonly createSession: CaptureSessionFactory = azureCaptureSession,
    private readonly persist: PersistSegment = (id, body) => api.meetings.appendSegment(id, body),
  ) {
    super();
  }

  /** True while `sessionId` is recording or connecting. */
  isCapturing(sessionId: number): boolean {
    return this.sessionId === sessionId;
  }

  /** The error to show in the view of `sessionId`, if any. */
  errorFor(sessionId: number): string | null {
    if (this.errorSessionId === sessionId && this.error) return this.error;
    return this.unsavedFor(sessionId).length > 0 ? SAVE_FAILED : null;
  }

  /** Phrases of `sessionId` whose write failed (negative ids), oldest first. */
  unsavedFor(sessionId: number): MeetingSegment[] {
    return this.unsaved.get(sessionId) ?? [];
  }

  /** Highest recording run used for `sessionId` in this browser tab. */
  lastRun(sessionId: number): number {
    return this.runs.get(sessionId) ?? 0;
  }

  /** True while the unsaved phrases of `sessionId` are being resent. */
  isResending(sessionId: number): boolean {
    return this.resending.has(sessionId);
  }

  /**
   * Forget unsaved phrases the user discarded (ids that aren't local are
   * ignored). A no-op while a resend runs: a phrase awaiting its write would
   * be saved anyway; the view disables Discard meanwhile.
   */
  discardUnsaved(sessionId: number, ids: ReadonlySet<number>): void {
    if (this.resending.has(sessionId)) return;
    const left = this.unsavedFor(sessionId).filter((s) => !ids.has(s.id));
    if (left.length !== this.unsavedFor(sessionId).length) this.setUnsaved(sessionId, left);
  }

  /** Try once more to save the unsaved phrases of `sessionId`; a no-op while one runs. */
  async resend(sessionId: number): Promise<void> {
    if (this.resending.has(sessionId)) return;
    this.resending.add(sessionId);
    this.notify();
    try {
      await this.resendEach(sessionId);
    } finally {
      this.resending.delete(sessionId);
      this.notify();
    }
  }

  private async resendEach(sessionId: number): Promise<void> {
    for (const local of [...this.unsavedFor(sessionId)]) {
      const { text, speaker_label, offset_ms } = local;
      let segment: MeetingSegment;
      try {
        segment = await this.persist(sessionId, { text, speaker_label, offset_ms: offset_ms ?? 0 });
      } catch {
        continue;
      }
      this.setUnsaved(sessionId, this.unsavedFor(sessionId).filter((s) => s.id !== local.id));
      this.emit({ type: "resolved", sessionId, localId: local.id, segment });
    }
  }

  /**
   * Align with a fresh list of open (unarchived) sessions: another window may
   * have archived, deleted or ended the one being recorded.
   */
  reconcile(sessions: { id: number; status: string }[]): void {
    if (this.sessionId === null) return;
    const id = this.sessionId;
    if (!sessions.some((s) => s.id === id && s.status !== "ended")) this.stop();
  }

  /** Whether a view of `sessionId` is on screen (the indicator then stays out). */
  isViewed(sessionId: number): boolean {
    return (this.viewers.get(sessionId) ?? 0) > 0;
  }

  /** Register a mounted view of `sessionId`; call the result on unmount. */
  view(sessionId: number): () => void {
    this.viewers.set(sessionId, (this.viewers.get(sessionId) ?? 0) + 1);
    this.notify();
    return () => {
      const left = (this.viewers.get(sessionId) ?? 1) - 1;
      if (left > 0) this.viewers.set(sessionId, left);
      else this.viewers.delete(sessionId);
      this.notify();
    };
  }

  /** Receive the running capture's segments and reconnects. */
  onEvent(listener: (event: CaptureEvent) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /** Start recording; refused (returns false) while another capture runs. */
  start(request: StartCapture): boolean {
    const { sessionId, lastRun, title = "", ...settings } = request;
    if (this.sessionId !== null) {
      if (this.sessionId !== sessionId) this.setError(sessionId, BUSY_ELSEWHERE);
      return false;
    }
    const generation = ++this.generation;
    this.sessionId = sessionId;
    this.title = title;
    this.starting = true;
    this.run = Math.max(lastRun, this.lastRun(sessionId)) + 1;
    this.runs.set(sessionId, this.run);
    this.setError(null, null);
    const live = () => generation === this.generation;
    this.session = this.createSession(settings, {
      onFinal: (phrase) => {
        if (live()) void this.saveSegment(sessionId, phrase);
      },
      onInterim: (text) => {
        if (!live()) return;
        this.interim = text;
        this.notify();
      },
      onReconnect: () => {
        if (!live()) return;
        this.run += 1;
        this.runs.set(sessionId, this.run);
        this.emit({ type: "reconnect", sessionId });
      },
      onLost: (message) => {
        if (!live()) return;
        this.reset();
        this.setError(sessionId, message);
      },
    });
    this.session.start().then(
      () => {
        if (!live()) return;
        this.starting = false;
        this.listening = true;
        this.notify();
      },
      (e: unknown) => {
        if (!live()) return;
        this.reset();
        this.setError(sessionId, e instanceof Error ? e.message : "Could not reach the speech service");
      },
    );
    this.watchUnload();
    this.notify();
    return true;
  }

  /** Stop the capture if it records one of `sessionIds` (archived, deleted, ended). */
  stopSessions(sessionIds: number[]): void {
    if (this.sessionId !== null && sessionIds.includes(this.sessionId)) this.stop();
  }

  /** Stop the running capture, whatever view started it. */
  stop(): void {
    if (this.sessionId === null) return;
    this.reset();
    this.notify();
  }

  private reset(): void {
    this.generation += 1;
    const session = this.session;
    this.session = null;
    this.sessionId = null;
    this.title = "";
    this.listening = false;
    this.starting = false;
    this.interim = "";
    if (typeof window !== "undefined") window.removeEventListener("beforeunload", onBeforeUnload);
    session?.stop();
  }

  private setError(sessionId: number | null, message: string | null): void {
    this.error = message;
    this.errorSessionId = sessionId;
    this.notify();
  }

  // A reload or window close would drop the capture: let the browser ask.
  private watchUnload(): void {
    if (typeof window !== "undefined") window.addEventListener("beforeunload", onBeforeUnload);
  }

  private emit(event: CaptureEvent): void {
    for (const listener of this.listeners) listener(event);
  }

  private async saveSegment(
    sessionId: number,
    phrase: { text: string; speakerLabel: string | null; offsetMs: number },
  ): Promise<void> {
    const speaker_label = phrase.speakerLabel ? `${this.run}:${phrase.speakerLabel}` : null;
    const body = { text: phrase.text, speaker_label, offset_ms: phrase.offsetMs };
    let segment: MeetingSegment;
    try {
      segment = await this.persist(sessionId, body);
    } catch {
      // Kept here, not only in a view that may be unmounted: the view shows it
      // again when reopened, the banner reports it, and the user resends it.
      segment = { id: --this.localIds, session_id: sessionId, ...body, created_at: new Date().toISOString() };
      this.setUnsaved(sessionId, [...this.unsavedFor(sessionId), segment]);
    }
    this.emit({ type: "segment", sessionId, segment });
  }

  private setUnsaved(sessionId: number, segments: MeetingSegment[]): void {
    if (segments.length > 0) this.unsaved.set(sessionId, segments);
    else this.unsaved.delete(sessionId);
    this.notify();
  }
}

/**
 * Swap a resent phrase's local copy (`localId`) for its saved row. The view may
 * have fetched the saved row already (drop the copy) or not hold the copy yet
 * (append the row).
 */
export function applyResolved(
  segments: MeetingSegment[],
  localId: number,
  saved: MeetingSegment,
): MeetingSegment[] {
  if (segments.some((s) => s.id === saved.id)) return segments.filter((s) => s.id !== localId);
  if (segments.some((s) => s.id === localId)) {
    return segments.map((s) => (s.id === localId ? saved : s));
  }
  return [...segments, saved];
}

/**
 * The transcript to show once a fetch returns: the fetched rows, then phrases
 * saved since the fetch's snapshot (already in `current`, absent from `rows`),
 * then the phrases still unsaved. Stale local copies in `current` are dropped:
 * `unsaved` is the truth for those.
 */
export function mergeTranscript(
  rows: MeetingSegment[],
  current: MeetingSegment[],
  unsaved: MeetingSegment[],
): MeetingSegment[] {
  const ids = new Set(rows.map((s) => s.id));
  const newer = current.filter((s) => s.id > 0 && !ids.has(s.id));
  return [...rows, ...newer, ...unsaved];
}

function onBeforeUnload(e: BeforeUnloadEvent): void {
  e.preventDefault();
  e.returnValue = "";
}

export const liveCaptureStore = new LiveCaptureStore();

/** Re-render on every change of the live capture. */
export function useLiveCapture(): LiveCaptureStore {
  useStoreVersion(liveCaptureStore);
  return liveCaptureStore;
}
