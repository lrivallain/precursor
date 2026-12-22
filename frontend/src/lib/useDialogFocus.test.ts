import { describe, expect, it } from "vitest";
import { nextFocusIndex } from "./useDialogFocus";

describe("nextFocusIndex", () => {
  it("moves forward and wraps to the first control", () => {
    expect(nextFocusIndex(3, 0, false)).toBe(1);
    expect(nextFocusIndex(3, 2, false)).toBe(0);
  });

  it("moves backward and wraps to the last control", () => {
    expect(nextFocusIndex(3, 1, true)).toBe(0);
    expect(nextFocusIndex(3, 0, true)).toBe(2);
  });

  it("enters from outside at the first or the last control", () => {
    expect(nextFocusIndex(3, -1, false)).toBe(0);
    expect(nextFocusIndex(3, -1, true)).toBe(2);
  });

  it("has nowhere to go without controls", () => {
    expect(nextFocusIndex(0, -1, false)).toBe(-1);
  });
});
