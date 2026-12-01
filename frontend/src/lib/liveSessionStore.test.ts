import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { liveCaptureStore } from "./liveCaptureStore";
import { LiveSessionStore } from "./liveSessionStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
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
    liveCaptureStore.sessionId = 1;
    try {
      expect(await refetches({ type: "meeting.changed", meeting_session_id: 1 })).toBe(true);
    } finally {
      liveCaptureStore.sessionId = null;
    }
  });
});
