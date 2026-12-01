import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RewindStore, type PendingRewind } from "./rewindStore";

const cut: PendingRewind = { fromId: 10, throughId: 14, droppedTurns: 2, mode: "edit", expiresAt: 0 };

describe("RewindStore", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("hides a cut confirmed in one copy in the other copy too", () => {
    const store = new RewindStore();
    store.retain("chat:1");
    store.retain("chat:1");
    store.queue("chat:1", cut, vi.fn(() => Promise.resolve(true)), 5000, null);
    expect(store.state("chat:1").pending).toEqual(cut);
    expect(store.state("chat:1").hidden).toEqual({ fromId: 10, throughId: 14 });
  });

  it("a send from the other copy flushes the same pending cut first", async () => {
    const store = new RewindStore();
    store.retain("chat:1"); // left, where Edit & resend was confirmed
    store.retain("chat:1"); // right, where the prompt is sent
    const run = vi.fn(() => Promise.resolve(true));
    store.queue("chat:1", cut, run, 5000, { before: "", prefill: "edited" });
    // The right copy's send awaits the shared flush before it posts.
    expect(await store.commit("chat:1")).toBe(true);
    expect(run).toHaveBeenCalledTimes(1);
    expect(store.state("chat:1").pending).toBeNull();
    // Every copy drops the committed rows once; nothing stays hidden, so
    // the resent prompt (a newer row) shows.
    expect(store.state("chat:1").hidden).toBeNull();
    expect(store.state("chat:1").committed).toEqual({ fromId: 10, throughId: 14, seq: 1 });
    vi.advanceTimersByTime(6000);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("a second flush waits for the one in flight", async () => {
    const store = new RewindStore();
    store.retain("chat:1");
    let finish!: (ok: boolean) => void;
    store.queue("chat:1", cut, () => new Promise<boolean>((r) => (finish = r)), 5000, null);
    const first = store.commit("chat:1");
    const second = store.commit("chat:1");
    finish(false);
    expect(await first).toBe(false);
    expect(await second).toBe(false);
    expect(store.state("chat:1").hidden).toBeNull();
    expect(store.state("chat:1").committed).toBeNull();
  });

  it("commits when the grace window passes", async () => {
    const store = new RewindStore();
    store.retain("chat:1");
    const run = vi.fn(() => Promise.resolve(true));
    store.queue("chat:1", cut, run, 5000, null);
    await vi.advanceTimersByTimeAsync(5000);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("undo in one copy drops the cut for all and hands back the edit", () => {
    const store = new RewindStore();
    store.retain("chat:1");
    store.retain("chat:1");
    const run = vi.fn(() => Promise.resolve(true));
    store.queue("chat:1", cut, run, 5000, { before: "mine", prefill: "edited" });
    expect(store.undo("chat:1")).toEqual({ before: "mine", prefill: "edited" });
    expect(store.state("chat:1").pending).toBeNull();
    vi.advanceTimersByTime(6000);
    expect(run).not.toHaveBeenCalled();
  });

  it("commits a queued cut only when the last copy leaves", () => {
    const store = new RewindStore();
    const left = store.retain("chat:1");
    const right = store.retain("chat:1");
    const run = vi.fn(() => Promise.resolve(true));
    store.queue("chat:1", cut, run, 5000, null);
    left();
    left();
    expect(run).not.toHaveBeenCalled();
    right();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("refuses a second cut while one is pending", () => {
    const store = new RewindStore();
    store.retain("chat:1");
    store.queue("chat:1", cut, () => Promise.resolve(true), 5000, null);
    store.queue("chat:1", { ...cut, fromId: 2 }, () => Promise.resolve(true), 5000, null);
    expect(store.state("chat:1").pending?.fromId).toBe(10);
  });

  it("ignores Undo once the cut is committing, and keeps it hidden until it lands", async () => {
    const store = new RewindStore();
    store.retain("chat:1");
    let finish!: (ok: boolean) => void;
    store.queue("chat:1", cut, () => new Promise<boolean>((r) => (finish = r)), 5000, { before: "", prefill: "p" });
    const flushing = store.commit("chat:1"); // a delayed commit, e.g. a slow server
    expect(store.state("chat:1").phase).toBe("committing");
    expect(store.undo("chat:1")).toBeNull();
    expect(store.state("chat:1").hidden).toEqual({ fromId: 10, throughId: 14 });
    finish(true);
    expect(await flushing).toBe(true);
    expect(store.state("chat:1").phase).toBe("idle");
    expect(store.state("chat:1").committed?.seq).toBe(1);
  });

  it("refuses a new rewind while one is committing, so it isn't cleared when the first lands", async () => {
    const store = new RewindStore();
    store.retain("chat:1");
    let finish!: (ok: boolean) => void;
    store.queue("chat:1", cut, () => new Promise<boolean>((r) => (finish = r)), 5000, null);
    const flushing = store.commit("chat:1");
    const second = vi.fn(() => Promise.resolve(true));
    store.queue("chat:1", { ...cut, fromId: 2 }, second, 5000, null);
    expect(store.state("chat:1").pending?.fromId).toBe(10);
    finish(true);
    await flushing;
    // Done: a new rewind can start now.
    store.queue("chat:1", { ...cut, fromId: 2 }, second, 5000, null);
    expect(store.state("chat:1").phase).toBe("queued");
    expect(store.state("chat:1").pending?.fromId).toBe(2);
  });
});
