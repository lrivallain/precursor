import { describe, expect, it } from "vitest";
import type { InstanceRow } from "./bridge";
import { colourToPin, logoColor, removeBlocker, renameBlocker, shownState } from "./instanceState";

function row(extra: Partial<InstanceRow> = {}): InstanceRow {
  return {
    name: "work",
    label: "work",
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
    role: "full",
    gateway: null,
    gateway_connected: null,
    ...extra,
  };
}

describe("instanceState", () => {
  it("shows busy over the reported state", () => {
    expect(shownState(row({ state: "running" }), true)).toBe("busy");
    expect(shownState(row({ state: "error" }), false)).toBe("error");
  });

  it("leaves an uncoloured default its logo and derives a colour for the others", () => {
    expect(logoColor(row({ name: "default", is_default: true, color: "" }))).toBeNull();
    expect(logoColor(row({ name: "default", is_default: true, color: "#ec4899" }))).toBe("#ec4899");
    expect(logoColor(row({ name: "default", is_default: true, color: "url(x)" }))).toBeNull();
    expect(logoColor(row())).toBe("#8b5cf6");
    expect(logoColor(row({ color: "" }))).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("renames a stopped named instance or default, and removes a stopped named one", () => {
    expect(renameBlocker(row(), false)).toBe("");
    expect(removeBlocker(row({ state: "error" }), false)).toBe("");
    expect(renameBlocker(row({ state: "running", running: true }), false)).toMatch(/Stop/);
    expect(removeBlocker(row({ state: "running", running: true }), false)).toMatch(/Stop/);
    expect(renameBlocker(row(), true)).toMatch(/Wait/);
    // `default` only changes the name shown: running is fine.
    const def = row({ name: "default", is_default: true, state: "running", running: true });
    expect(renameBlocker(def, false)).toBe("");
    expect(renameBlocker(def, true)).toMatch(/Wait/);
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
