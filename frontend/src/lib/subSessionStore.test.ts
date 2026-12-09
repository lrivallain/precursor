import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { SubSessionChildrenStore } from "./subSessionStore";
import type { SubSession } from "./subSessions";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as SubSession[]));
vi.mock("./apiClient", () => ({ call: () => fetchAll() }));

const refetches = async (event: BusEvent, children: SubSession[] = []) => {
  fetchAll.mockResolvedValue(children);
  return refetchesOn((bus) => new SubSessionChildrenStore("p1", bus), fetchAll, event, true);
};

const child = { conversation_id: "c1", status: "running" } as SubSession;

describe("SubSessionChildrenStore", () => {
  it.each<BusEvent>([
    { type: "sub-session.changed", parent_id: "p1" },
    { type: "sub-session.changed", parent_id: null },
  ])("refetches on %o", async (event) => {
    expect(await refetches(event)).toBe(true);
  });

  it("ignores another parent's sub-session event", async () => {
    expect(await refetches({ type: "sub-session.changed", parent_id: "p2" })).toBe(false);
  });

  it("follows status events only when it has children", async () => {
    const event: BusEvent = { type: "stream.ended", chat_id: 3 };
    expect(await refetches(event)).toBe(false);
    expect(await refetches(event, [child])).toBe(true);
  });
});
