import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { fakeEventBus, refetchesOn } from "./fakeEventBus";
import { ChatListStore } from "./chatListStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
vi.mock("./api", () => ({ api: { chats: { list: () => fetchAll() } } }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new ChatListStore(bus), fetchAll, event, prime);

describe("ChatListStore", () => {
  it.each<BusEvent>([
    { type: "chat.changed", chat_id: null },
    { type: "message.changed", chat_id: 3 },
    { type: "approval.changed", chat_id: 3 },
    { type: "stream.ended", chat_id: 3 },
    { type: "read.changed", chat_id: 3 },
  ])("refetches on %o", async (event) => {
    expect(await refetches(event)).toBe(true);
  });

  it.each<BusEvent>([
    { type: "message.changed", topic_id: 1, chat_id: null },
    { type: "read.changed", agent_session_id: 2 },
    { type: "stream.started", chat_id: 3 },
  ])("ignores %o", async (event) => {
    expect(await refetches(event)).toBe(false);
  });

  it("sums unread across chats", async () => {
    fetchAll.mockResolvedValueOnce([{ unread_count: 2 }, { unread_count: 0 }, { unread_count: 3 }] as never[]);
    const store = new ChatListStore(fakeEventBus());
    expect(store.unread()).toBe(0);
    await store.load();
    expect(store.unread()).toBe(5);
  });
});
