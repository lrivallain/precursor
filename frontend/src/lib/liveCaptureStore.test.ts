import { describe, expect, it, vi } from "vitest";
import { BUSY_ELSEWHERE, LiveCaptureStore, SAVE_FAILED, applyResolved, mergeTranscript, type CaptureEvent } from "./liveCaptureStore";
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

});

describe("LiveCaptureStore: transcript writes and session changes", () => {
  it("keeps a phrase it could not save, without retrying, until it is resent", async () => {
    const { store, sessions, persist, events } = setup();
    persist.mockRejectedValueOnce(new Error("offline"));
    store.start({ sessionId: 3, lastRun: 0 });
    sessions[0].callbacks.onFinal({ text: "kept", speakerLabel: null, offsetMs: 7 });
    await flush();
    expect(persist).toHaveBeenCalledTimes(1);
    expect(store.errorFor(3)).toBe(SAVE_FAILED);
    expect(store.isCapturing(3)).toBe(true);
    const [local] = store.unsavedFor(3);
    expect(local.text).toBe("kept");
    expect(local.id).toBeLessThan(0);
    expect(events[0]).toEqual({ type: "segment", sessionId: 3, segment: local });

    // Still kept after the capture stops (the view shows it when reopened).
    store.stop();
    expect(store.unsavedFor(3)).toHaveLength(1);

    await store.resend(3);
    expect(persist).toHaveBeenLastCalledWith(3, { text: "kept", speaker_label: null, offset_ms: 7 });
    expect(store.unsavedFor(3)).toHaveLength(0);
    expect(store.errorFor(3)).toBeNull();
    const resolved = events[1];
    expect(resolved.type === "resolved" && resolved.localId).toBe(local.id);
  });

  it("keeps a phrase whose resend fails too", async () => {
    const { store, sessions, persist } = setup();
    persist.mockRejectedValue(new Error("offline"));
    store.start({ sessionId: 3, lastRun: 0 });
    sessions[0].callbacks.onFinal({ text: "kept", speakerLabel: null, offsetMs: 0 });
    await flush();
    await store.resend(3);
    expect(store.unsavedFor(3)).toHaveLength(1);
  });

  it("never hands out a run twice for a session, whatever the view says", async () => {
    const { store, sessions, persist } = setup();
    store.start({ sessionId: 1, lastRun: 2 });
    sessions[0].callbacks.onReconnect();
    store.stop();
    expect(store.lastRun(1)).toBe(4);
    // A view reloaded before any phrase of run 4 was saved only knows run 2.
    store.start({ sessionId: 1, lastRun: 2 });
    sessions[1].callbacks.onFinal({ text: "x", speakerLabel: "Guest-1", offsetMs: 0 });
    await flush();
    expect(persist).toHaveBeenLastCalledWith(1, { text: "x", speaker_label: "5:Guest-1", offset_ms: 0 });
    // Other sessions keep their own numbering.
    store.stop();
    expect(store.lastRun(2)).toBe(0);
  });

  it("stops when another window archives, deletes or ends the session", () => {
    const { store } = setup();
    store.start({ sessionId: 1, lastRun: 0 });
    store.reconcile([{ id: 1, status: "active" }, { id: 2, status: "ended" }]);
    expect(store.isCapturing(1)).toBe(true);
    store.reconcile([{ id: 1, status: "ended" }]);
    expect(store.sessionId).toBeNull();
    store.start({ sessionId: 2, lastRun: 0 });
    store.reconcile([{ id: 1, status: "active" }]);
    expect(store.sessionId).toBeNull();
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

const seg = (id: number, text = `p${id}`) =>
  ({ id, session_id: 1, text, speaker_label: null, offset_ms: 0, created_at: "now" }) as MeetingSegment;

describe("LiveCaptureStore: resending unsaved phrases", () => {
  async function withUnsaved(count: number) {
    const ctx = setup();
    ctx.persist.mockRejectedValue(new Error("offline"));
    ctx.store.start({ sessionId: 3, lastRun: 0 });
    for (let i = 0; i < count; i++) {
      ctx.sessions[0].callbacks.onFinal({ text: `t${i}`, speakerLabel: null, offsetMs: i });
    }
    await flush();
    ctx.persist.mockReset();
    return ctx;
  }

  it("runs one resend at a time per session", async () => {
    const { store, persist } = await withUnsaved(1);
    let release!: () => void;
    persist.mockImplementation(
      (sessionId, body) =>
        new Promise((res) => {
          release = () => res({ id: 50, session_id: sessionId, created_at: "now", ...body } as MeetingSegment);
        }),
    );
    const first = store.resend(3);
    expect(store.isResending(3)).toBe(true);
    await store.resend(3);
    await flush();
    expect(persist).toHaveBeenCalledTimes(1);
    release();
    await first;
    expect(store.isResending(3)).toBe(false);
    expect(store.unsavedFor(3)).toHaveLength(0);
  });

  it("forgets discarded phrases, and never resends them", async () => {
    const { store, persist } = await withUnsaved(2);
    const [a, b] = store.unsavedFor(3);
    store.discardUnsaved(3, new Set([a.id, 99]));
    expect(store.unsavedFor(3)).toEqual([b]);
    persist.mockImplementation(async (sessionId, body) => ({ id: 60, session_id: sessionId, created_at: "now", ...body }) as MeetingSegment);
    await store.resend(3);
    expect(persist).toHaveBeenCalledTimes(1);
    expect(persist.mock.calls[0][1].text).toBe(b.text);
  });

  it("ignores a discard while a resend runs, so a written phrase can't come back", async () => {
    const { store, persist, events } = await withUnsaved(1);
    const [a] = store.unsavedFor(3);
    persist.mockImplementation(async (sessionId, body) => {
      store.discardUnsaved(3, new Set([a.id]));
      expect(store.unsavedFor(3)).toEqual([a]);
      return { id: 70, session_id: sessionId, created_at: "now", ...body } as MeetingSegment;
    });
    await store.resend(3);
    expect(store.unsavedFor(3)).toHaveLength(0);
    const resolved = events.at(-1);
    expect(resolved?.type === "resolved" && resolved.segment.id).toBe(70);
    expect(store.isResending(3)).toBe(false);
  });
});

describe("applyResolved", () => {
  it("replaces the local copy with the saved row", () => {
    expect(applyResolved([seg(1), seg(-1)], -1, seg(5)).map((s) => s.id)).toEqual([1, 5]);
  });

  it("drops the local copy when a fetch already brought the saved row", () => {
    expect(applyResolved([seg(5), seg(-1)], -1, seg(5)).map((s) => s.id)).toEqual([5]);
  });

  it("appends the saved row when the view doesn't hold the copy yet", () => {
    expect(applyResolved([seg(1)], -1, seg(5)).map((s) => s.id)).toEqual([1, 5]);
  });
});

describe("mergeTranscript", () => {
  it("keeps phrases saved after the fetch's snapshot", () => {
    const merged = mergeTranscript([seg(1), seg(2)], [seg(3)], []);
    expect(merged.map((s) => s.id)).toEqual([1, 2, 3]);
  });

  it("does not duplicate phrases already in the fetch", () => {
    const merged = mergeTranscript([seg(1), seg(2)], [seg(2), seg(3)], []);
    expect(merged.map((s) => s.id)).toEqual([1, 2, 3]);
  });

  it("shows the unsaved phrases and drops stale local copies", () => {
    const merged = mergeTranscript([seg(1)], [seg(-1), seg(-2)], [seg(-2)]);
    expect(merged.map((s) => s.id)).toEqual([1, -2]);
  });
});
