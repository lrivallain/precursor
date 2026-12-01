import { describe, expect, it } from "vitest";
import { shortcutsWith } from "../../lib/shortcuts";
import { APP_TAB_ACTIONS, chordOf } from "./useTabShortcuts";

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
    expect(chordOf(key({ metaKey: true, key: "t", code: "KeyT" }), appMac)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, shiftKey: true, key: "t", code: "KeyT" }), appMac)).toBe("mod+shift+KeyT");
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), appMac)).toBe("ctrl+Tab");
    expect(chordOf(key({ ctrlKey: true, key: "t", code: "KeyT" }), appPc)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, key: "t", code: "KeyT" }), browserMac)).toBeNull();
    expect(chordOf(key({ ctrlKey: true, key: "Tab", code: "Tab" }), browserPc)).toBeNull();
  });

  it("reads letters from the character typed and digits from the key", () => {
    // AZERTY: ⌘Z sits on KeyW and stays undo; ⌘W sits on KeyZ.
    expect(chordOf(key({ metaKey: true, key: "z", code: "KeyW" }), appMac)).toBe("mod+KeyZ");
    expect(chordOf(key({ metaKey: true, key: "w", code: "KeyZ" }), appMac)).toBe("mod+KeyW");
    expect(chordOf(key({ metaKey: true, shiftKey: true, key: "T", code: "KeyT" }), appMac)).toBe("mod+shift+KeyT");
    // Russian: Ctrl+T types "е" on KeyT, ⌘W "ц" on KeyW.
    expect(chordOf(key({ ctrlKey: true, key: "е", code: "KeyT" }), appPc)).toBe("mod+KeyT");
    expect(chordOf(key({ metaKey: true, key: "ц", code: "KeyW" }), appMac)).toBe("mod+KeyW");
    // AZERTY ⌘1 types "&".
    expect(chordOf(key({ metaKey: true, key: "&", code: "Digit1" }), appMac)).toBe("mod+Digit1");
  });

  it("leaves ⌃T to text fields on a Mac", () => {
    expect(chordOf(key({ ctrlKey: true, key: "t", code: "KeyT", tag: "TEXTAREA" }), appMac)).toBeNull();
  });

  it("leaves ⌥ chords alone, in a browser and in the app", () => {
    expect(chordOf(key({ altKey: true, code: "Digit2" }), browserMac)).toBeNull();
    expect(chordOf(key({ altKey: true, key: "t", code: "KeyT" }), appMac)).toBeNull();
    expect(chordOf(key({ key: "t", code: "KeyT" }), browserMac)).toBeNull();
  });
});

describe("the installed app's tab keys", () => {
  it("handles exactly the chords the registry lists", () => {
    expect(Object.keys(APP_TAB_ACTIONS).sort()).toEqual(shortcutsWith("chord").map(([id]) => id).sort());
  });
});
