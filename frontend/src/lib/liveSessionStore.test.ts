import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { LiveSessionStore } from "./liveSessionStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
const capture = vi.hoisted(() => ({ sessionId: null as number | null, reconcile: vi.fn() }));
vi.mock("./liveCaptureStore", () => ({ liveCaptureStore: capture }));
vi.mock("./api", () => ({ api: { meetings: { listSessions: () => fetchAll() } } }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new LiveSessionStore(bus), fetchAll, event, prime);

describe("LiveSessionStore", () => {
  it("follows meeting changes once the list is loaded", async () => {
    expect(await refetches({ type: "meeting.changed", meeting_session_id: 1 }, true)).toBe(true);
  });

  it("ignores them before the first load", async () => {
    expect(await refetches({ type: "meeting.changed", meeting_session_id: 1 })).toBe(false);
  });

  it("follows them while a capture runs, even before the first load", async () => {
    capture.sessionId = 1;
    try {
      expect(await refetches({ type: "meeting.changed", meeting_session_id: 1 })).toBe(true);
    } finally {
      capture.sessionId = null;
    }
  });

  it("reconciles the capture with every fresh list", async () => {
    fetchAll.mockResolvedValueOnce([{ id: 1 }] as never[]);
    capture.reconcile.mockClear();
    await new LiveSessionStore().load();
    expect(capture.reconcile).toHaveBeenCalledWith([{ id: 1 }]);
  });
});
