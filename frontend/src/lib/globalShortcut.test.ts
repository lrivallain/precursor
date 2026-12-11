import { describe, expect, it } from "vitest";
import { keyName, recordShortcut, shortcutLabel, type KeyLike } from "./globalShortcut";

function press(code: string, mods: Partial<KeyLike> = {}): KeyLike {
  return { code, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, ...mods };
}

describe("keyName", () => {
  it("names letters, digits, Space and F1-F12 by their position", () => {
    expect(keyName("KeyP")).toBe("p");
    expect(keyName("Digit7")).toBe("7");
    expect(keyName("Space")).toBe("space");
    expect(keyName("F12")).toBe("f12");
  });

  it("refuses the keys a shortcut can't use", () => {
    expect(keyName("F13")).toBeNull();
    expect(keyName("Comma")).toBeNull();
    expect(keyName("Enter")).toBeNull();
  });
});

describe("recordShortcut", () => {
  it("waits while only modifiers are held", () => {
    expect(recordShortcut(press("AltLeft", { altKey: true }))).toBeNull();
    expect(recordShortcut(press("MetaRight", { metaKey: true }))).toBeNull();
  });

  it("records the modifiers in a fixed order, then the key", () => {
    expect(recordShortcut(press("Space", { shiftKey: true, altKey: true }))).toEqual({ spec: "alt+shift+space" });
    expect(recordShortcut(press("KeyK", { metaKey: true, ctrlKey: true }))).toEqual({ spec: "ctrl+cmd+k" });
  });

  it("says why a press can't be a shortcut", () => {
    expect(recordShortcut(press("KeyA"))).toEqual({ problem: "Hold Ctrl, Alt or ⌘/Win with the key." });
    expect(recordShortcut(press("KeyA", { shiftKey: true }))).toEqual({ problem: "Hold Ctrl, Alt or ⌘/Win with the key." });
    expect(recordShortcut(press("Comma", { altKey: true }))).toEqual({
      problem: "Use a letter, a digit, Space or F1-F12 as the key.",
    });
  });
});

describe("shortcutLabel", () => {
  it("writes it the macOS way", () => {
    expect(shortcutLabel("alt+shift+space", true)).toBe("⌥⇧Space");
    expect(shortcutLabel("ctrl+cmd+k", true)).toBe("⌃⌘K");
  });

  it("writes it the Windows and Linux way", () => {
    expect(shortcutLabel("alt+shift+space", false)).toBe("Alt+Shift+Space");
    expect(shortcutLabel("cmd+f5", false)).toBe("Win+F5");
  });
});
