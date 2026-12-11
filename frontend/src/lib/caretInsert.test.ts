import { describe, expect, it } from "vitest";
import { spliceText } from "./caretInsert";

describe("spliceText", () => {
  it("inserts at the caret", () => {
    expect(spliceText("ab", 1, 1, "\n")).toBe("a\nb");
  });
  it("replaces the selection", () => {
    expect(spliceText("hello world", 5, 11, "\n")).toBe("hello\n");
  });
});
