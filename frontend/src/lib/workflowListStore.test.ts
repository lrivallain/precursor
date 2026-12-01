import { describe, expect, it, vi } from "vitest";
import type { BusEvent } from "./events";
import { fakeEventBus, refetchesOn } from "./fakeEventBus";
import { WorkflowListStore } from "./workflowListStore";

const fetchAll = vi.hoisted(() => vi.fn(async () => [] as never[]));
vi.mock("./api", () => ({ api: { workflows: { list: () => fetchAll() } } }));

const refetches = (event: BusEvent, prime = false) =>
  refetchesOn((bus) => new WorkflowListStore(bus), fetchAll, event, prime);

describe("WorkflowListStore", () => {
  it("refetches on workflow changes only", async () => {
    expect(await refetches({ type: "workflow.changed", workflow_id: 1 })).toBe(true);
    expect(await refetches({ type: "agent.changed", agent_session_id: 1 })).toBe(false);
  });

  it("upserts and removes locally", () => {
    const store = new WorkflowListStore(fakeEventBus());
    store.upsert({ id: 1, name: "a" } as never);
    store.upsert({ id: 2, name: "b" } as never);
    store.upsert({ id: 1, name: "a2" } as never);
    expect(store.list()?.map((w) => w.name)).toEqual(["b", "a2"]);
    store.remove(2);
    expect(store.list()?.map((w) => w.name)).toEqual(["a2"]);
  });
});

describe("WorkflowListStore polling", () => {
  it("runs one timer for every reader, polls only while a workflow runs, and stops with the last reader", async () => {
    vi.useFakeTimers();
    try {
      const store = new WorkflowListStore(fakeEventBus());
      store.patch([{ id: 1, status: "completed" }] as never);
      const stopA = store.startPolling();
      const stopB = store.startPolling();
      fetchAll.mockClear();
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetchAll).not.toHaveBeenCalled();
      store.patch([{ id: 1, status: "running" }] as never);
      fetchAll.mockResolvedValue([{ id: 1, status: "running" }] as never);
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetchAll).toHaveBeenCalledOnce();
      stopA();
      stopA();
      await vi.advanceTimersByTimeAsync(2000);
      expect(fetchAll).toHaveBeenCalledTimes(2);
      stopB();
      await vi.advanceTimersByTimeAsync(6000);
      expect(fetchAll).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
});
