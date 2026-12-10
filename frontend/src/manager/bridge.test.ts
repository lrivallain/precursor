import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { errorMessage, watchBridge, type BridgeHost, type ManagerBridge } from "./bridge";

function host(): BridgeHost & EventTarget {
  return new EventTarget() as BridgeHost & EventTarget;
}

const api = { snapshot: async () => ({ instances: [], named_colors: {}, suggested_port: 0, version: "" }) };

function watch(h: BridgeHost) {
  const seen: (ManagerBridge | null)[] = [];
  const stop = watchBridge((b) => seen.push(b), 1000, h);
  return { seen, stop };
}

describe("watchBridge", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("reports the bridge at once when it is already there", () => {
    const h = host();
    h.pywebview = { api };
    expect(watch(h).seen).toEqual([api]);
  });

  it("waits for pywebviewready", async () => {
    const h = host();
    h.pywebview = { api: {} };
    const { seen } = watch(h);
    await vi.advanceTimersByTimeAsync(500);
    // Still filling in: not ready yet.
    h.dispatchEvent(new Event("pywebviewready"));
    expect(seen).toEqual([]);
    h.pywebview = { api };
    h.dispatchEvent(new Event("pywebviewready"));
    expect(seen).toEqual([api]);
    // The timeout is cleared: no null afterwards.
    await vi.advanceTimersByTimeAsync(1000);
    expect(seen).toEqual([api]);
  });

  it("reports null after the timeout, then a bridge that comes late", async () => {
    const h = host();
    const { seen } = watch(h);
    await vi.advanceTimersByTimeAsync(1000);
    expect(seen).toEqual([null]);
    h.pywebview = { api };
    h.dispatchEvent(new Event("pywebviewready"));
    expect(seen).toEqual([null, api]);
    // Only once: the listener is gone.
    h.dispatchEvent(new Event("pywebviewready"));
    expect(seen).toEqual([null, api]);
  });

  it("stops listening once unsubscribed", async () => {
    const h = host();
    const { seen, stop } = watch(h);
    stop();
    await vi.advanceTimersByTimeAsync(1000);
    h.pywebview = { api };
    h.dispatchEvent(new Event("pywebviewready"));
    expect(seen).toEqual([]);
  });
});

describe("errorMessage", () => {
  it("reads the message of an error or an error-like object", () => {
    expect(errorMessage(new Error("Stop it first."))).toBe("Stop it first.");
    expect(errorMessage({ name: "InstanceError", message: "InstanceError: taken" })).toBe("taken");
    expect(errorMessage("plain")).toBe("plain");
    expect(errorMessage({ message: "" })).toBe("Something went wrong.");
  });
});
