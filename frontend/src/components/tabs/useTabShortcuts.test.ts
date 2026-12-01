import { describe, expect, it } from "vitest";
import { chordOf } from "./useTabShortcuts";

function key(init: Partial<KeyboardEvent> & { tag?: string }): KeyboardEvent {
  const target = { tagName: init.tag ?? "BODY", isContentEditable: false, closest: () => null };
  return { metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, key: "", code: "", target, ...init } as KeyboardEvent;
}

const appMac = { installed: true, mac: true };
const browserMac = { installed: false, mac: true };
const appPc = { installed: true, mac: false };
const browserPc = { installed: false, mac: false };

describe("chordOf", () => {
  it("takes ⌘ (Ctrl off a Mac) and ⌃Tab in the installed app only", () => {
    expect(chordOf(key({ metaKey: true, code: "KeyT" }), appMac)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, shiftKey: true, code: "KeyT" }), appMac)).toBe("mod+shift+KeyT");
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), appMac)).toBe("ctrl+Tab");
    expect(chordOf(key({ ctrlKey: true, code: "KeyT" }), appPc)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, code: "KeyT" }), browserMac)).toBeNull();
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), browserPc)).toBeNull();
  });

  it("leaves ⌃T to text fields on a Mac", () => {
    expect(chordOf(key({ ctrlKey: true, code: "KeyT", tag: "TEXTAREA" }), appMac)).toBeNull();
  });

  it("takes the ⌥ twins on a Mac only, outside text fields", () => {
    expect(chordOf(key({ altKey: true, code: "Digit2" }), browserMac)).toBe("alt+Digit2");
    expect(chordOf(key({ altKey: true, code: "Digit2", tag: "TEXTAREA" }), browserMac)).toBeNull();
    expect(chordOf(key({ altKey: true, code: "Digit2" }), browserPc)).toBeNull();
    expect(chordOf(key({ code: "KeyT" }), browserMac)).toBeNull();
  });
});
