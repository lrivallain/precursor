import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { errorMessage, getBridge, type BridgeHost } from "./bridge";

function host(): BridgeHost & EventTarget {
  return new EventTarget() as BridgeHost & EventTarget;
}

const api = { snapshot: async () => ({ instances: [], named_colors: {}, suggested_port: 0, version: "" }) };

describe("getBridge", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("resolves at once when the bridge is already there", async () => {
    const h = host();
    h.pywebview = { api };
    await expect(getBridge(1000, h)).resolves.toBe(api);
  });

  it("waits for pywebviewready", async () => {
    const h = host();
    h.pywebview = { api: {} };
    const pending = getBridge(1000, h);
    await vi.advanceTimersByTimeAsync(500);
    h.pywebview = { api };
    h.dispatchEvent(new Event("pywebviewready"));
    await expect(pending).resolves.toBe(api);
  });

  it("gives up with null after the timeout", async () => {
    const h = host();
    const pending = getBridge(1000, h);
    await vi.advanceTimersByTimeAsync(1000);
    await expect(pending).resolves.toBeNull();
    // A late event changes nothing (the listener is gone).
    h.pywebview = { api };
    h.dispatchEvent(new Event("pywebviewready"));
    await expect(pending).resolves.toBeNull();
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
