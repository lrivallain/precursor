import { describe, expect, it } from "vitest";
import { holdView, isViewHeld } from "./viewHolds";

describe("viewHolds", () => {
  it("counts each view and releases once", () => {
    const a = holdView("chat:1");
    const b = holdView("chat:1");
    a();
    a();
    expect(isViewHeld("chat:1")).toBe(true);
    b();
    expect(isViewHeld("chat:1")).toBe(false);
  });
});
