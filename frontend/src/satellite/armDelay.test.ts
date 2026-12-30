import { describe, expect, it } from "vitest";
import { armed, restartOn } from "./armDelay";

describe("armed", () => {
  it("waits for focus, then a moment", () => {
    expect(armed(null, 10_000)).toBe(false);
    expect(armed(1_000, 1_500)).toBe(false);
    expect(armed(1_000, 1_800)).toBe(true);
  });

  it("starts again on any click before it is armed, not after", () => {
    expect(restartOn("input", 1_000, 1_500)).toBe(1_500);
    expect(restartOn("input", 1_000, 2_000)).toBe(1_000);
    expect(restartOn("blur", 1_000, 2_000)).toBeNull();
    expect(restartOn("focus", null, 3_000)).toBe(3_000);
  });
});
