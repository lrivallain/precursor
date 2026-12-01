import { describe, expect, it } from "vitest";
import { tabStatus, type TabStatusSources } from "./tabStatus";
import type { AgentSession, Chat, TopicNode } from "./types";

function sources(over: Partial<TabStatusSources> = {}): TabStatusSources {
  return {
    isStreaming: () => false,
    approvals: () => 0,
    tree: [{ id: 1, children: [], unread_count: 2 } as unknown as TopicNode],
    chats: [{ id: 4, unread_count: 0 } as Chat],
    agents: [{ id: 7, status: "needs_approval", unread_count: 0 } as AgentSession],
    ...over,
  };
}

describe("tabStatus", () => {
  it("puts an approval ahead of a stream, and a stream ahead of unread", () => {
    expect(tabStatus({ kind: "topic", id: 1 }, sources())).toBe("unread");
    expect(tabStatus({ kind: "topic", id: 1 }, sources({ isStreaming: () => true }))).toBe("streaming");
    expect(tabStatus({ kind: "topic", id: 1 }, sources({ isStreaming: () => true, approvals: () => 1 }))).toBe(
      "waiting",
    );
  });

  it("reads agents from their status and says nothing for a quiet chat or no target", () => {
    expect(tabStatus({ kind: "agent", id: 7 }, sources())).toBe("waiting");
    const done = [{ id: 7, status: "completed", unread_count: 1 } as AgentSession];
    expect(tabStatus({ kind: "agent", id: 7 }, sources({ agents: done }))).toBe("done");
    expect(tabStatus({ kind: "chat", id: 4 }, sources())).toBeNull();
    expect(tabStatus(null, sources())).toBeNull();
  });
});
