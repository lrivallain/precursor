import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { TopicTreeStore } from "./topicStores";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
vi.mock("./api", () => ({ api: { topics: { tree: () => fetchAll() }, collections: { list: () => fetchAll() } } }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new TopicTreeStore(bus), fetchAll, event, prime);

describe("TopicTreeStore", () => {
  it.each<BusEvent>([
    { type: "topic.changed", topic_id: 1 },
    { type: "message.changed", topic_id: 1, chat_id: null },
    { type: "approval.changed", topic_id: 1, chat_id: null },
    { type: "read.changed", topic_id: 1 },
  ])("refetches on %o", async (event) => {
    expect(await refetches(event)).toBe(true);
  });

  it.each<BusEvent>([
    { type: "message.changed", topic_id: 1, chat_id: 2 },
    { type: "read.changed", agent_session_id: 2 },
    { type: "chat.changed", chat_id: 2 },
  ])("ignores %o", async (event) => {
    expect(await refetches(event)).toBe(false);
  });
});
