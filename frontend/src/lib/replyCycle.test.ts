import { describe, expect, it } from "vitest";
import { isModifierKey, replyPlaceholder, tabReply } from "./replyCycle";

const items = ["first", "second", "third"];

describe("tabReply", () => {
  it("inserts the first suggestion in an empty draft", () => {
    expect(tabReply(items, "", null, false)).toEqual({ index: 0, text: "first" });
  });

  it("cycles forward while the draft is the inserted suggestion", () => {
    expect(tabReply(items, "first", { index: 0, text: "first" }, false)).toEqual({ index: 1, text: "second" });
    expect(tabReply(items, "third", { index: 2, text: "third" }, false)).toEqual({ index: 0, text: "first" });
  });

  it("cycles backwards with Shift+Tab", () => {
    expect(tabReply(items, "first", { index: 0, text: "first" }, true)).toEqual({ index: 2, text: "third" });
  });

  it("leaves Tab alone once the draft was edited", () => {
    expect(tabReply(items, "first!", { index: 0, text: "first" }, false)).toBeNull();
  });

  it("leaves Tab alone when the user took over (no cycle) on a non-empty draft", () => {
    expect(tabReply(items, "first", null, false)).toBeNull();
  });

  it("keeps Shift+Tab for the focus in an empty draft", () => {
    expect(tabReply(items, "", null, true)).toBeNull();
  });

  it("does nothing without suggestions", () => {
    expect(tabReply([], "", null, false)).toBeNull();
  });

  it("drops a cycle whose suggestions changed", () => {
    expect(tabReply(["other"], "first", { index: 0, text: "first" }, false)).toBeNull();
  });
});

describe("replyPlaceholder", () => {
  it("shows the first suggestion and how many there are", () => {
    expect(replyPlaceholder(items)).toBe("first  ·  Tab to use it, again for the next (3)");
    expect(replyPlaceholder(["only"])).toBe("only  ·  Tab to use it");
    expect(replyPlaceholder([])).toBeNull();
  });
});

describe("isModifierKey", () => {
  it("tells modifiers from keys that edit or move the caret", () => {
    expect(isModifierKey("Shift")).toBe(true);
    expect(isModifierKey("ArrowLeft")).toBe(false);
    expect(isModifierKey("a")).toBe(false);
  });
});
