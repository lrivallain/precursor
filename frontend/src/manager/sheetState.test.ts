import { describe, expect, it } from "vitest";
import type { InstanceRow } from "./bridge";
import { liveSheet, quickPromptOpen, removeTarget, type SheetState } from "./sheetState";

const rows = [{ name: "default" }, { name: "work" }, { name: "lab" }] as InstanceRow[];

describe("removeTarget", () => {
  it("is the row the dialog was opened for, whatever is selected", () => {
    expect(removeTarget({ kind: "remove", name: "lab" }, rows)?.name).toBe("lab");
    expect(removeTarget({ kind: "remove", name: "gone" }, rows)).toBeNull();
    expect(removeTarget({ kind: "add" }, rows)).toBeNull();
    expect(removeTarget(null, rows)).toBeNull();
  });
});

describe("liveSheet", () => {
  it("closes the Remove dialog once its instance has gone", () => {
    const sheet: SheetState = { kind: "remove", name: "work" };
    expect(liveSheet(sheet, rows)).toBe(sheet);
    expect(liveSheet(sheet, rows.filter((r) => r.name !== "work"))).toBeNull();
  });

  it("leaves other dialogs, and waits for the first snapshot", () => {
    const add: SheetState = { kind: "add" };
    expect(liveSheet(add, [])).toBe(add);
    const remove: SheetState = { kind: "remove", name: "work" };
    expect(liveSheet(remove, null)).toBe(remove);
    expect(liveSheet(null, rows)).toBeNull();
  });
});

describe("quickPromptOpen", () => {
  it("is true for the quick prompt's dialog only", () => {
    expect(quickPromptOpen({ kind: "quick" })).toBe(true);
    expect(quickPromptOpen({ kind: "add" })).toBe(false);
    expect(quickPromptOpen(null)).toBe(false);
  });
});
