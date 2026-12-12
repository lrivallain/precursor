import { describe, expect, it } from "vitest";
import type { InstanceRow } from "./bridge";
import { colourToPin, logoColor, removeBlocker, renameBlocker, shownState } from "./instanceState";

function row(extra: Partial<InstanceRow> = {}): InstanceRow {
  return {
    name: "work",
    is_default: false,
    port: 9100,
    color: "#8b5cf6",
    state: "stopped",
    error: null,
    running: false,
    url: null,
    version: "",
    data_dir: "/d",
    env_file: "/d/.env",
    log_file: null,
    login_item: false,
    deletable_data: true,
    ...extra,
  };
}

describe("instanceState", () => {
  it("shows busy over the reported state", () => {
    expect(shownState(row({ state: "running" }), true)).toBe("busy");
    expect(shownState(row({ state: "error" }), false)).toBe("error");
  });

  it("leaves default its logo and derives a colour for the others", () => {
    expect(logoColor(row({ name: "default", is_default: true, color: "" }))).toBeNull();
    expect(logoColor(row())).toBe("#8b5cf6");
    expect(logoColor(row({ color: "" }))).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("renames and removes a stopped named instance only", () => {
    expect(renameBlocker(row(), false)).toBe("");
    expect(removeBlocker(row({ state: "error" }), false)).toBe("");
    expect(renameBlocker(row({ state: "running", running: true }), false)).toMatch(/Stop/);
    expect(removeBlocker(row({ state: "running", running: true }), false)).toMatch(/Stop/);
    expect(renameBlocker(row(), true)).toMatch(/Wait/);
    expect(renameBlocker(row({ name: "default", is_default: true }), false)).toMatch(/default/);
    expect(removeBlocker(row({ name: "default", is_default: true }), false)).toMatch(/default/);
  });

  it("pins the derived colour of an uncoloured instance before a rename", () => {
    const pinned = colourToPin(row({ color: "" }));
    expect(pinned).toBe(logoColor(row({ color: "" })));
    expect(pinned).toMatch(/^#[0-9a-f]{6}$/);
    expect(colourToPin(row())).toBeNull();
    expect(colourToPin(row({ name: "default", is_default: true, color: "" }))).toBeNull();
  });
});
