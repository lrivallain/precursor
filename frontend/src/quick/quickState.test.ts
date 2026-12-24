import { describe, expect, it } from "vitest";
import type { QuickInstance, QuickSnapshot } from "./bridge";
import {
  BRAND,
  accentOf,
  agentBlocker,
  digitHint,
  initialInstance,
  composing,
  keyAction,
  pressOf,
  placeholder,
  sendingLabel,
  type KeyPress,
} from "./quickState";

const DEFAULT: QuickInstance = { name: "default", label: "default", is_default: true, color: "", state: "running" };
const WORK: QuickInstance = { name: "work", label: "work", is_default: false, color: "#f59e0b", state: "stopped" };

function snapshot(instance: string): QuickSnapshot {
  return { instances: [DEFAULT, WORK], instance, mode: "chat", shortcut: "⌥⇧Space", platform: "darwin" };
}

function key(k: string, mods: Partial<KeyPress> = {}): KeyPress {
  return { key: k, code: "", metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, ...mods };
}

describe("initialInstance", () => {
  it("opens on the remembered instance", () => {
    expect(initialInstance(snapshot("work"))).toBe(WORK);
  });

  it("falls back to the first one when it is gone", () => {
    expect(initialInstance(snapshot("lab"))).toBe(DEFAULT);
    expect(initialInstance({ ...snapshot("x"), instances: [] })).toBeNull();
  });
});

describe("accentOf", () => {
  it("uses the instance's colour, and the brand's for default", () => {
    expect(accentOf(WORK)).toBe("#f59e0b");
    expect(accentOf(DEFAULT)).toBe(BRAND);
    expect(accentOf(null)).toBe(BRAND);
  });
});

describe("keyAction", () => {
  it("leaves keys to an input method while it composes", () => {
    expect(keyAction(key("Enter", { isComposing: true }), true)).toBeNull();
    expect(keyAction(key("Enter", { keyCode: 229 }), true)).toBeNull();
    expect(keyAction(key("Escape", { isComposing: true }), true)).toBeNull();
    // A React event: the synthetic one has no isComposing, its native event does.
    const react = { isComposing: undefined, nativeEvent: key("Enter", { isComposing: true }) };
    expect(keyAction(pressOf(react), true)).toBeNull();
    expect(composing(key("a"))).toBe(false);
  });

  it("sends and opens on Enter, and stays in the background with the command key", () => {
    expect(keyAction(key("Enter"), true)).toEqual({ type: "send", open: true });
    expect(keyAction(key("Enter", { metaKey: true }), true)).toEqual({ type: "send", open: false });
    expect(keyAction(key("Enter", { ctrlKey: true }), false)).toEqual({ type: "send", open: false });
    // ⌃ is not the command key on a Mac.
    expect(keyAction(key("Enter", { ctrlKey: true }), true)).toEqual({ type: "send", open: true });
  });

  it("leaves Shift+Enter and IME composition to the text area", () => {
    expect(keyAction(key("Enter", { shiftKey: true }), true)).toBeNull();
    expect(keyAction(key("Enter", { altKey: true }), true)).toEqual({ type: "newline" });
    expect(keyAction(key("Enter", { altKey: true }), false)).toEqual({ type: "newline" });
    expect(keyAction(key("Enter", { isComposing: true }), true)).toBeNull();
  });

  it("toggles the mode on Tab and picks an instance on ⌘1-9", () => {
    expect(keyAction(key("Tab"), true)).toEqual({ type: "toggle-mode" });
    expect(keyAction(key("Tab", { shiftKey: true }), true)).toBeNull();
    expect(keyAction(key("2", { code: "Digit2", metaKey: true }), true)).toEqual({ type: "instance", index: 1 });
    expect(keyAction(key("2", { code: "Digit2" }), true)).toBeNull();
    expect(keyAction(key("0", { code: "Digit0", metaKey: true }), true)).toBeNull();
  });

  it("reports Escape", () => {
    expect(keyAction(key("Escape"), false)).toEqual({ type: "escape" });
  });
});

describe("texts", () => {
  it("says where the prompt goes", () => {
    expect(placeholder("chat", WORK)).toBe("New chat on work…");
    expect(placeholder("agent", DEFAULT)).toBe("A task for an agent on default…");
  });

  it("says a stopped instance starts first", () => {
    expect(sendingLabel(WORK)).toBe("Starting work…");
    expect(sendingLabel(DEFAULT)).toBe("Sending…");
  });

  it("hints the instance shortcuts up to the ninth", () => {
    expect(digitHint(0, true)).toBe("⌘1");
    expect(digitHint(2, false)).toBe("Ctrl+3");
    expect(digitHint(9, true)).toBe("");
  });
});

describe("agentBlocker", () => {
  it("blocks Agent mode only when the running instance has it off", () => {
    expect(agentBlocker(DEFAULT, { running: true, agents_enabled: false, topics: [] })).toMatch(/Agents mode is off/);
    expect(agentBlocker(DEFAULT, { running: true, agents_enabled: true, topics: [] })).toBe("");
    expect(agentBlocker(WORK, { running: false, agents_enabled: false, topics: [] })).toBe("");
    expect(agentBlocker(DEFAULT, null)).toBe("");
  });
});
