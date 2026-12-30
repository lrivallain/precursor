import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { ElicitationListStore } from "./elicitationStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
vi.mock("./apiClient", () => ({ call: () => fetchAll() }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new ElicitationListStore(bus), fetchAll, event, prime);

describe("ElicitationListStore", () => {
  it.each<BusEvent>([
    { type: "elicitation.changed", chat_id: 1 },
    { type: "stream.ended", topic_id: 2 },
    { type: "bus.reconnected" },
  ])("refetches on %o", async (event) => {
    expect(await refetches(event)).toBe(true);
  });

  it("ignores other events", async () => {
    expect(await refetches({ type: "approval.changed", topic_id: 1 })).toBe(false);
  });
});
