import { describe, expect, it } from "vitest";
import { chordOf } from "./useTabShortcuts";

function key(init: Partial<KeyboardEvent> & { tag?: string }): KeyboardEvent {
  const target = { tagName: init.tag ?? "BODY", isContentEditable: false, closest: () => null };
  return { metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, key: "", code: "", target, ...init } as KeyboardEvent;
}

describe("chordOf", () => {
  it("names ⌘ and ⌃Tab chords in the installed app only", () => {
    expect(chordOf(key({ metaKey: true, code: "KeyT" }), true)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, shiftKey: true, code: "KeyT" }), true)).toBe("mod+shift+KeyT");
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), true)).toBe("ctrl+Tab");
    expect(chordOf(key({ metaKey: true, code: "KeyT" }), false)).toBeNull();
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), false)).toBeNull();
  });

  it("takes the ⌥ twins only outside text fields", () => {
    expect(chordOf(key({ altKey: true, code: "Digit2" }), false)).toBe("alt+Digit2");
    expect(chordOf(key({ altKey: true, code: "Digit2", tag: "TEXTAREA" }), false)).toBeNull();
    expect(chordOf(key({ code: "KeyT" }), false)).toBeNull();
  });
});
