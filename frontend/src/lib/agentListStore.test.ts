import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { refetchesOn } from "./fakeEventBus";
import { AgentListStore } from "./agentListStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
vi.mock("./api", () => ({ api: { agents: { list: () => fetchAll() } } }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new AgentListStore(bus), fetchAll, event, prime);

describe("AgentListStore", () => {
  it.each<BusEvent>([
    { type: "agent.changed", agent_session_id: 1 },
    { type: "workflow.changed", workflow_id: 1 },
    { type: "read.changed", agent_session_id: 1 },
  ])("refetches on %o", async (event) => {
    expect(await refetches(event)).toBe(true);
  });

  it.each<BusEvent>([
    { type: "read.changed", chat_id: 2, agent_session_id: 1 },
    { type: "chat.changed", chat_id: 2 },
  ])("ignores %o", async (event) => {
    expect(await refetches(event)).toBe(false);
  });
});
