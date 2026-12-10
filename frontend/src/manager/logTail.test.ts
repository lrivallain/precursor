import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LogTail } from "./bridge";
import { pollLogTail } from "./logTail";

const TAIL: LogTail = { path: "/d/log", lines: ["a"] };

describe("pollLogTail", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("reads now and on every tick, and not at all once stopped", async () => {
    const log_tail = vi.fn(async () => TAIL);
    const seen: LogTail[] = [];
    const stop = pollLogTail({ log_tail }, "work", 1000, (t) => seen.push(t));
    await vi.advanceTimersByTimeAsync(2000);
    expect(log_tail).toHaveBeenCalledTimes(3);
    expect(log_tail).toHaveBeenCalledWith("work", 200);
    expect(seen).toHaveLength(3);
    stop();
    await vi.advanceTimersByTimeAsync(5000);
    expect(log_tail).toHaveBeenCalledTimes(3);
  });

  it("drops a read that lands after the stop, and never overlaps reads", async () => {
    let finish: (t: LogTail) => void = () => {};
    const log_tail = vi.fn(() => new Promise<LogTail>((resolve) => (finish = resolve)));
    const seen: LogTail[] = [];
    const stop = pollLogTail({ log_tail }, "work", 1000, (t) => seen.push(t));
    await vi.advanceTimersByTimeAsync(3000);
    expect(log_tail).toHaveBeenCalledTimes(1);
    stop();
    finish(TAIL);
    await vi.advanceTimersByTimeAsync(0);
    expect(seen).toEqual([]);
  });

  it("keeps polling after a failed read", async () => {
    const log_tail = vi.fn().mockRejectedValueOnce(new Error("locked")).mockResolvedValue(TAIL);
    const seen: LogTail[] = [];
    const stop = pollLogTail({ log_tail }, "work", 1000, (t) => seen.push(t));
    await vi.advanceTimersByTimeAsync(1000);
    expect(seen).toEqual([TAIL]);
    stop();
  });
});
