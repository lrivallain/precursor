import { describe, expect, it } from "vitest";
import { currentMark, DragGroup, dropSideOn } from "./useDragReorder";

describe("currentMark", () => {
  const hover = { id: "b", side: "after" as const, drag: "a" };

  it("shows the mark during the drag that set it", () => {
    expect(currentMark(hover, "a")).toEqual({ id: "b", side: "after" });
  });

  it("drops a mark left over once its drag ends or another starts", () => {
    expect(currentMark(hover, null)).toBeNull();
    expect(currentMark(hover, "c")).toBeNull();
    expect(currentMark(null, "a")).toBeNull();
  });
});

describe("dropSideOn", () => {
  it("takes the mark's side only on the marked item", () => {
    expect(dropSideOn({ id: "b", side: "after" }, "b")).toBe("after");
    expect(dropSideOn({ id: "b", side: "after" }, "c")).toBe("before");
    expect(dropSideOn(null, "c")).toBe("before");
  });
});

describe("DragGroup", () => {
  it("shares the dragged item and tells subscribers when it changes", () => {
    const group = new DragGroup<string>();
    let calls = 0;
    const off = group.subscribe(() => calls++);
    group.set("a");
    group.set("a");
    expect(group.get()).toBe("a");
    group.set(null);
    off();
    group.set("b");
    expect(calls).toBe(2);
  });
});
