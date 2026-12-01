import type { ConversationTranscriber } from "microsoft-cognitiveservices-speech-sdk";
import { api } from "./api";

/** What a capture session is asked to record. */
export interface CaptureSettings {
  /** BCP-47 language tag, e.g. "en-US" / "fr-FR". */
  lang?: string;
  /** Selected input deviceId (e.g. a virtual loopback). Undefined = default. */
  deviceId?: string;
  /** Also capture the default microphone and mix it with the selected device. */
  captureMic?: boolean;
}

/** A finalized, diarized phrase, with its offset from the recording start. */
export interface CapturedPhrase {
  text: string;
  speakerLabel: string | null;
  offsetMs: number;
}

/** How a capture session reports back to its owner (the live capture store). */
export interface CaptureCallbacks {
  onFinal: (phrase: CapturedPhrase) => void;
  onInterim: (text: string) => void;
  /** A transparent reconnect re-established the session (not the first connect). */
  onReconnect: () => void;
  /** The reconnect budget is spent: the recording is over. */
  onLost: (message: string) => void;
}

/** The part of a capture session the store drives; a fake replaces it in tests. */
export interface CaptureSession {
  /** Resolves once live; rejects when the first connect fails. */
  start(): Promise<void>;
  stop(): void;
}

export type CaptureSessionFactory = (
  settings: CaptureSettings,
  callbacks: CaptureCallbacks,
) => CaptureSession;

const MAX_RECONNECT_ATTEMPTS = 6;
const TOKEN_REFRESH_MS = 8 * 60 * 1000;

/**
 * Live, diarized speech-to-text via **Azure ConversationTranscriber**.
 *
 * The browser captures a selected input device (typically a virtual loopback
 * carrying the meeting's audio), optionally mixed with the local microphone,
 * and streams it to Azure with the Speech SDK. The subscription key never
 * reaches the client: the backend mints a short-lived token
 * (``GET /api/stt/token``).
 *
 * Azure closes a continuous-transcription WebSocket after ~20 minutes whatever
 * the token (surfaced as "StatusCode: 1006"). Rather than end the recording,
 * the session is re-established (fresh token, socket and capture devices), so a
 * long meeting survives repeated cycles. Offsets are measured from the original
 * start so timestamps stay continuous. The attempt counter resets after any
 * successful (re)connect and only stops a real outage from looping forever.
 *
 * It holds no React state: the live capture store owns it, so the recording
 * outlives the view that started it.
 */
export class AzureCaptureSession implements CaptureSession {
  private transcriber: ConversationTranscriber | null = null;
  // We own the MediaStreams (rather than letting the SDK open the device) so
  // teardown can stop their tracks: the SDK's close() alone leaves the OS
  // capture indicator on.
  private streams: MediaStream[] = [];
  private audioCtx: AudioContext | null = null;
  private startMs = 0;
  private refreshTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  // Set by stop() so an in-flight cancel/sessionStopped doesn't reconnect.
  private stopped = false;
  // A drop fires both `canceled` and `sessionStopped`: reconnect only once.
  private reconnecting = false;
  private attempts = 0;
  private lastError: string | null = null;

  constructor(
    private readonly settings: CaptureSettings,
    private readonly callbacks: CaptureCallbacks,
  ) {}

  start(): Promise<void> {
    return this.connect(false);
  }

  stop(): void {
    this.stopped = true;
    this.reconnecting = false;
    this.clearTimers();
    const t = this.transcriber;
    this.transcriber = null;
    // Release the tracks synchronously so the capture indicator clears at once:
    // the SDK's stop/close callbacks may never fire when the socket is gone.
    this.releaseMedia();
    if (t) {
      try {
        t.stopTranscribingAsync(
          () => t.close(),
          () => t.close(),
        );
      } catch {
        /* already stopped */
      }
    }
  }

  private clearTimers(): void {
    if (this.refreshTimer !== null) clearInterval(this.refreshTimer);
    if (this.reconnectTimer !== null) clearTimeout(this.reconnectTimer);
    this.refreshTimer = null;
    this.reconnectTimer = null;
  }

  private releaseMedia(): void {
    for (const stream of this.streams) {
      for (const track of stream.getTracks()) {
        try {
          track.stop();
        } catch {
          /* already stopped */
        }
      }
    }
    this.streams = [];
    const ctx = this.audioCtx;
    this.audioCtx = null;
    if (ctx && ctx.state !== "closed") void ctx.close().catch(() => {});
  }

  private async openFeed(): Promise<MediaStream> {
    const { deviceId, captureMic } = this.settings;
    const primary = await navigator.mediaDevices.getUserMedia({
      audio: deviceId ? { deviceId: { exact: deviceId } } : true,
    });
    this.streams = [primary];
    // Mix in the default microphone so both sides of a hybrid meeting (in-room
    // and remote) are transcribed.
    if (!captureMic || !deviceId) return primary;
    const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
    this.streams.push(mic);
    const ctx = new AudioContext();
    this.audioCtx = ctx;
    const dest = ctx.createMediaStreamDestination();
    ctx.createMediaStreamSource(primary).connect(dest);
    ctx.createMediaStreamSource(mic).connect(dest);
    return dest.stream;
  }

  // Establish (or re-establish) the session with a fresh token and devices, so
  // a reconnect never reuses a socket or track the SDK already tore down.
  private async connect(isReconnect: boolean): Promise<void> {
    this.clearTimers();
    const { token, endpoint, language } = await api.stt.getToken();
    // Lazy-loaded so the ~450KB SDK only ships when capture is used.
    const sdk = await import("microsoft-cognitiveservices-speech-sdk");
    const speechConfig = sdk.SpeechConfig.fromEndpoint(new URL(endpoint));
    speechConfig.authorizationToken = token;
    speechConfig.speechRecognitionLanguage =
      this.settings.lang || language || (typeof navigator !== "undefined" ? navigator.language : "en-US");
    const feed = await this.openFeed();
    if (this.stopped) {
      this.releaseMedia();
      return;
    }
    const transcriber = new sdk.ConversationTranscriber(
      speechConfig,
      sdk.AudioConfig.fromStreamInput(feed),
    );
    transcriber.transcribing = (_s, e) => this.callbacks.onInterim(e.result.text);
    transcriber.transcribed = (_s, e) => {
      if (e.result.reason !== sdk.ResultReason.RecognizedSpeech || !e.result.text.trim()) return;
      this.callbacks.onFinal({
        text: e.result.text,
        speakerLabel: e.result.speakerId || null,
        offsetMs: Math.max(0, Date.now() - this.startMs),
      });
      this.callbacks.onInterim("");
    };
    transcriber.canceled = (_s, e) => {
      if (this.stopped) return;
      if (e.reason === sdk.CancellationReason.Error) {
        this.lastError = e.errorDetails || "Speech connection lost";
      }
      this.scheduleReconnect();
    };
    transcriber.sessionStopped = () => {
      if (!this.stopped) this.scheduleReconnect();
    };
    this.transcriber = transcriber;
    await new Promise<void>((resolve, reject) => {
      transcriber.startTranscribingAsync(
        () => resolve(),
        (err) => reject(new Error(typeof err === "string" ? err : "Could not start capture")),
      );
    });
    this.onConnected(isReconnect);
  }

  private onConnected(isReconnect: boolean): void {
    // stop() may land while startTranscribingAsync is pending: arm nothing.
    if (this.stopped) return;
    // Reconnects keep the original start so offsets stay continuous.
    if (this.startMs === 0) this.startMs = Date.now();
    this.reconnecting = false;
    this.attempts = 0;
    this.lastError = null;
    // Azure re-numbers speakers on each new session.
    if (isReconnect) this.callbacks.onReconnect();
    // Tokens live ~10 min: hand the live transcriber a fresh one before expiry.
    this.refreshTimer = setInterval(() => {
      void (async () => {
        const t = this.transcriber;
        if (!t) return;
        try {
          t.authorizationToken = (await api.stt.getToken()).token;
        } catch {
          /* Transient failure; the next tick retries before expiry. */
        }
      })();
    }, TOKEN_REFRESH_MS);
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.reconnecting) return;
    this.reconnecting = true;
    const t = this.transcriber;
    this.transcriber = null;
    if (t) {
      try {
        t.close();
      } catch {
        /* already closed */
      }
    }
    this.clearTimers();
    this.releaseMedia();
    this.attempts += 1;
    if (this.attempts > MAX_RECONNECT_ATTEMPTS) {
      this.reconnecting = false;
      this.callbacks.onLost(this.lastError || "Lost connection to the speech service");
      return;
    }
    const backoff = Math.min(500 * this.attempts, 4000);
    this.reconnectTimer = setTimeout(() => {
      void this.connect(true).catch(() => {
        this.reconnecting = false;
        this.scheduleReconnect();
      });
    }, backoff);
  }
}

export const azureCaptureSession: CaptureSessionFactory = (settings, callbacks) =>
  new AzureCaptureSession(settings, callbacks);
