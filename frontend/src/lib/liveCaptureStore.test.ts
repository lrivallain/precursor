import { describe, expect, it, vi } from "vitest";
import { BUSY_ELSEWHERE, LiveCaptureStore, SAVE_FAILED, type CaptureEvent } from "./liveCaptureStore";
import type { CaptureCallbacks, CaptureSession, CaptureSettings } from "./liveCaptureSession";
import type { MeetingSegment } from "./types";

interface FakeSession extends CaptureSession {
  settings: CaptureSettings;
  callbacks: CaptureCallbacks;
  stopped: boolean;
  connect: () => void;
  fail: (message: string) => void;
}

function setup() {
  const sessions: FakeSession[] = [];
  const persist = vi.fn(
    async (sessionId: number, body: { text: string; speaker_label: string | null; offset_ms: number }) =>
      ({ id: persist.mock.calls.length, session_id: sessionId, created_at: "now", ...body }) as MeetingSegment,
  );
  const store = new LiveCaptureStore((settings, callbacks) => {
    let resolve!: () => void;
    let reject!: (e: Error) => void;
    const ready = new Promise<void>((res, rej) => {
      resolve = res;
      reject = rej;
    });
    const session: FakeSession = {
      settings,
      callbacks,
      stopped: false,
      start: () => ready,
      stop: () => {
        session.stopped = true;
      },
      connect: resolve,
      fail: (message) => reject(new Error(message)),
    };
    sessions.push(session);
    return session;
  }, persist);
  const events: CaptureEvent[] = [];
  store.onEvent((e) => events.push(e));
  return { store, sessions, persist, events };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

describe("LiveCaptureStore", () => {
  it("starts, goes live and stops", async () => {
    const { store, sessions } = setup();
    expect(store.start({ sessionId: 1, lastRun: 0, lang: "fr-FR", title: "Standup" })).toBe(true);
    expect(store.starting).toBe(true);
    expect(store.isCapturing(1)).toBe(true);
    expect(store.title).toBe("Standup");
    expect(sessions[0].settings).toEqual({ lang: "fr-FR" });

    sessions[0].connect();
    await flush();
    expect(store.starting).toBe(false);
    expect(store.listening).toBe(true);

    store.stop();
    expect(sessions[0].stopped).toBe(true);
    expect(store.sessionId).toBeNull();
    expect(store.listening).toBe(false);
  });

  it("refuses a second capture until the first is stopped", async () => {
    const { store, sessions } = setup();
    store.start({ sessionId: 1, lastRun: 0 });
    expect(store.start({ sessionId: 2, lastRun: 0 })).toBe(false);
    expect(store.errorFor(2)).toBe(BUSY_ELSEWHERE);
    expect(store.errorFor(1)).toBeNull();
    // Starting the same session again is a no-op, not an error.
    expect(store.start({ sessionId: 1, lastRun: 0 })).toBe(false);
    expect(sessions).toHaveLength(1);

    store.stop();
    expect(store.start({ sessionId: 2, lastRun: 0 })).toBe(true);
    expect(store.errorFor(2)).toBeNull();
    expect(sessions).toHaveLength(2);
  });

  it("keeps recording and saving with no listener or viewer left", async () => {
    const { store, sessions, persist } = setup();
    const notified = vi.fn();
    const unsubscribe = store.subscribe(notified);
    const unview = store.view(1);
    store.start({ sessionId: 1, lastRun: 2 });
    sessions[0].connect();
    await flush();
    unsubscribe();
    unview();
    expect(store.isViewed(1)).toBe(false);

    sessions[0].callbacks.onFinal({ text: "hello", speakerLabel: "Guest-1", offsetMs: 40 });
    await flush();
    expect(sessions[0].stopped).toBe(false);
    expect(store.listening).toBe(true);
    expect(persist).toHaveBeenCalledWith(1, { text: "hello", speaker_label: "3:Guest-1", offset_ms: 40 });
  });

  it("emits saved segments and moves to a new run on reconnect", async () => {
    const { store, sessions, events } = setup();
    store.start({ sessionId: 7, lastRun: 0 });
    sessions[0].connect();
    sessions[0].callbacks.onReconnect();
    sessions[0].callbacks.onFinal({ text: "hi", speakerLabel: "Guest-2", offsetMs: 5 });
    await flush();
    expect(events.map((e) => e.type)).toEqual(["reconnect", "segment"]);
    const seg = events[1];
    expect(seg.type === "segment" && seg.segment.speaker_label).toBe("2:Guest-2");
  });

  it("retries a failed write once", async () => {
    const { store, sessions, persist, events } = setup();
    persist.mockRejectedValueOnce(new Error("blip"));
    store.start({ sessionId: 3, lastRun: 0 });
    sessions[0].callbacks.onFinal({ text: "saved", speakerLabel: null, offsetMs: 0 });
    await flush();
    expect(persist).toHaveBeenCalledTimes(2);
    expect(store.errorFor(3)).toBeNull();
    const seg = events[0];
    expect(seg.type === "segment" && seg.segment.id).toBeGreaterThan(0);
  });

  it("reports a phrase it could not save, keeps it and keeps recording", async () => {
    const { store, sessions, persist, events } = setup();
    persist.mockRejectedValueOnce(new Error("offline")).mockRejectedValueOnce(new Error("offline"));
    store.start({ sessionId: 3, lastRun: 0 });
    sessions[0].callbacks.onFinal({ text: "kept", speakerLabel: null, offsetMs: 0 });
    await flush();
    expect(store.errorFor(3)).toBe(SAVE_FAILED);
    expect(store.isCapturing(3)).toBe(true);
    const seg = events[0];
    expect(seg.type === "segment" && seg.segment.text).toBe("kept");
    expect(seg.type === "segment" && seg.segment.id).toBeLessThan(0);
    // The next successful write clears the warning.
    sessions[0].callbacks.onFinal({ text: "back", speakerLabel: null, offsetMs: 1 });
    await flush();
    expect(store.errorFor(3)).toBeNull();
  });

  it("stops when its session is archived, deleted or ended, even while starting", () => {
    const { store, sessions } = setup();
    store.start({ sessionId: 8, lastRun: 0 });
    expect(store.starting).toBe(true);
    store.stopSessions([2, 3]);
    expect(store.isCapturing(8)).toBe(true);
    store.stopSessions([3, 8]);
    expect(store.sessionId).toBeNull();
    expect(sessions[0].stopped).toBe(true);
  });

  it("reports a failed start to its session and frees the capture", async () => {
    const { store, sessions } = setup();
    store.start({ sessionId: 4, lastRun: 0 });
    sessions[0].fail("No microphone");
    await flush();
    expect(store.sessionId).toBeNull();
    expect(store.errorFor(4)).toBe("No microphone");
    expect(sessions[0].stopped).toBe(true);
  });

  it("ignores a superseded session's late callbacks", async () => {
    const { store, sessions, events } = setup();
    store.start({ sessionId: 1, lastRun: 0 });
    store.stop();
    sessions[0].connect();
    sessions[0].callbacks.onFinal({ text: "late", speakerLabel: null, offsetMs: 0 });
    sessions[0].callbacks.onInterim("late");
    await flush();
    expect(store.listening).toBe(false);
    expect(store.interim).toBe("");
    expect(events).toHaveLength(0);
  });

  it("ends the capture when the connection is lost for good", () => {
    const { store, sessions } = setup();
    store.start({ sessionId: 5, lastRun: 0 });
    sessions[0].callbacks.onLost("Lost connection");
    expect(store.sessionId).toBeNull();
    expect(store.errorFor(5)).toBe("Lost connection");
  });
});
