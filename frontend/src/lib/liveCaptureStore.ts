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
  | { type: "reconnect"; sessionId: number };

export const SAVE_FAILED =
  "A phrase couldn't be saved to the transcript. Recording continues; check the connection.";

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
    return this.errorSessionId === sessionId ? this.error : null;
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
    this.run = lastRun + 1;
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
    let segment = await this.persistWithRetry(sessionId, body);
    if (segment) {
      if (this.errorFor(sessionId) === SAVE_FAILED) this.setError(null, null);
    } else {
      // No view may be mounted to show the phrase: say so in the banner too.
      this.setError(sessionId, SAVE_FAILED);
      segment = { id: -Date.now(), session_id: sessionId, ...body, created_at: new Date().toISOString() };
    }
    this.emit({ type: "segment", sessionId, segment });
  }

  private async persistWithRetry(
    sessionId: number,
    body: Parameters<PersistSegment>[1],
  ): Promise<MeetingSegment | null> {
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        return await this.persist(sessionId, body);
      } catch {
        /* retried once below, then reported */
      }
    }
    return null;
  }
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
