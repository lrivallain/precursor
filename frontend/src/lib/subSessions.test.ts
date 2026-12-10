import { describe, expect, it } from "vitest";
import { childrenSummary, statusLook, subSessionHint, subSessionPath, type SubSession } from "./subSessions";

function child(status: SubSession["status"], kind: SubSession["kind"] = "chat"): SubSession {
  return {
    conversation_id: `id-${status}`,
    kind,
    title: `Child ${status}`,
    url: "http://localhost/x",
    status,
    outcome: null,
    last_message_id: 0,
    depth: 1,
    parent: null,
    children: 0,
    created_at: null,
    tree_turns_left: null,
  };
}

describe("sub-session helpers", () => {
  it("links each kind to its permalink", () => {
    expect(subSessionPath(child("idle", "chat"))).toBe("/chats/id/id-idle");
    expect(subSessionPath(child("idle", "topic"))).toBe("/topics/id/id-idle");
    expect(subSessionPath(child("idle", "agent"))).toBe("/agents/id-idle");
  });

  it("reads a resting child as done and a waiting one as needing the user", () => {
    expect(statusLook("idle").label).toBe("Done");
    expect(statusLook("needs_approval").label).toMatch(/approval/);
    expect(statusLook("running").dot).toContain("animate-pulse");
  });

  it("names the kind and status in the hint", () => {
    expect(subSessionHint(child("failed", "agent"))).toBe("Agent · Failed\nChild failed");
  });

  it("summarises children busiest first", () => {
    const summary = childrenSummary([child("idle"), child("running"), child("idle"), child("queued")]);
    expect(summary).toBe("1 running · 1 queued · 2 done");
    expect(childrenSummary([])).toBe("");
  });
});
