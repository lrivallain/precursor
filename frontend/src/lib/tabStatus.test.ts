import { describe, expect, it } from "vitest";
import { newTab } from "./tabs";
import { finishedRunKey, statusTargetKey, tabStatus, tabTargetOf, waitingTargets, type TabStatusSources } from "./tabStatus";
import type { AgentSession, Chat, TopicNode, Workflow } from "./types";

function sources(over: Partial<TabStatusSources> = {}): TabStatusSources {
  return {
    isStreaming: () => false,
    approvals: () => 0,
    tree: [{ id: 1, children: [], unread_count: 2 } as unknown as TopicNode],
    chats: [{ id: 4, unread_count: 0 } as Chat],
    agents: [{ id: 7, status: "needs_approval", unread_count: 0 } as AgentSession],
    workflows: [{ id: 9, status: "running" } as Workflow],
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

  it("waits on a tool server's question like on an approval", () => {
    const asking = sources({ elicitations: (kind, id) => (kind === "chat" && id === 4 ? 1 : 0) });
    expect(tabStatus({ kind: "chat", id: 4 }, asking)).toBe("waiting");
    expect(tabStatus({ kind: "topic", id: 1 }, asking)).toBe("unread");
  });

  it("reads agents from their status and says nothing for a quiet chat or no target", () => {
    expect(tabStatus({ kind: "agent", id: 7 }, sources())).toBe("waiting");
    const done = [{ id: 7, status: "completed", unread_count: 1 } as AgentSession];
    expect(tabStatus({ kind: "agent", id: 7 }, sources({ agents: done }))).toBe("done");
    expect(tabStatus({ kind: "chat", id: 4 }, sources())).toBeNull();
    expect(tabStatus(null, sources())).toBeNull();
  });

  it("reads workflows from their status: running, needs you, finished", () => {
    expect(tabStatus({ kind: "workflow", id: 9 }, sources())).toBe("streaming");
    const flow = (status: Workflow["status"]) => sources({ workflows: [{ id: 9, status } as Workflow] });
    expect(tabStatus({ kind: "workflow", id: 9 }, flow("awaiting_approval"))).toBe("waiting");
    expect(tabStatus({ kind: "workflow", id: 9 }, flow("completed"))).toBe("done");
    expect(tabStatus({ kind: "workflow", id: 9 }, flow("failed"))).toBe("error");
    expect(tabStatus({ kind: "workflow", id: 9 }, flow("idle"))).toBeNull();
  });
});

describe("tabTargetOf", () => {
  it("prefers the reported target, else reads a workflow from the URL", () => {
    expect(tabTargetOf({ ...newTab("a", "/workflows/9/run/latest", 0) })).toEqual({ kind: "workflow", id: 9 });
    expect(tabTargetOf({ ...newTab("a", "/workflows/9", 0), target: { kind: "agent", id: 1 } })).toEqual({ kind: "agent", id: 1 });
    expect(tabTargetOf(newTab("a", "/workflows", 0))).toBeNull();
    expect(tabTargetOf(newTab("a", "/chats/x", 0))).toBeNull();
  });
});

describe("finishedRunKey", () => {
  it("names a finished run, and changes with the next one", () => {
    const flow = (over: Partial<Workflow>) => sources({ workflows: [{ id: 9, status: "completed", run_count: 3, finished_at: "t1", ...over } as Workflow] });
    const target = { kind: "workflow", id: 9 } as const;
    expect(finishedRunKey(target, flow({}))).toBe("9:completed:3:t1");
    expect(finishedRunKey(target, flow({ run_count: 4, finished_at: "t2", status: "failed" }))).toBe("9:failed:4:t2");
    expect(finishedRunKey(target, flow({ status: "running" }))).toBeNull();
    expect(finishedRunKey({ kind: "agent", id: 9 }, flow({}))).toBeNull();
  });
});

describe("waitingTargets", () => {
  it("counts a target open in two panes once", () => {
    const a = { ...newTab("a", "/chats/x", 0), target: { kind: "chat" as const, id: 4 } };
    const b = { ...newTab("b", "/chats/x?y=1", 0), target: { kind: "chat" as const, id: 4 } };
    const c = newTab("c", "/workflows/9", 0);
    expect(statusTargetKey(a)).toBe(statusTargetKey(b));
    const statuses = new Map([["a", "waiting" as const], ["b", "waiting" as const], ["c", "waiting" as const]]);
    expect(waitingTargets([a, b, c], statuses)).toBe(2);
  });
});
