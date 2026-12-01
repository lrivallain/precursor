import { useEffect } from "react";
import { isModalOpen } from "../../lib/openModal";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";

// Installed as an app (PWA), the window takes ⌘T, ⌘W, ⌘⇧T, ⌘1…9 and ⌃Tab
// (Ctrl on Windows and Linux). In a browser tab those stay the browser's, never
// overridden. On a Mac, the ⌥ twins work in a browser too, outside text fields:
// ⌥T, ⌥W, ⌥⇧T, ⌥1…9, ⌥[ and ⌥]. Elsewhere Alt+digit is the browser's own tab
// key, so a browser tab relies on the tab bar and the palette. Only ⌘ counts
// on a Mac, so ⌃T (transpose) and friends keep working in text fields. Keys
// are read from `code`, since ⌥ changes the character a key types on a Mac.

function isInstalledApp(): boolean {
  return ["standalone", "window-controls-overlay", "minimal-ui"].some(
    (mode) => window.matchMedia?.(`(display-mode: ${mode})`).matches,
  );
}

const IS_MAC = typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform);

function isTyping(e: KeyboardEvent): boolean {
  const el = e.target as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || !!el.closest?.(".monaco-editor");
}

type TabAction = () => void;

export interface ShortcutContext {
  /** Running as an installed app (PWA), where the browser's tab keys are free. */
  installed: boolean;
  mac: boolean;
}

/** The chord as `<mod|ctrl|alt>+[shift+]<code>`, or null when it can't be a tab shortcut. */
export function chordOf(e: KeyboardEvent, { installed, mac }: ShortcutContext): string | null {
  const mod = modifierOf(e, mac);
  const shift = e.shiftKey ? "shift+" : "";
  if (mod === "ctrl" && e.key === "Tab") return installed ? `ctrl+${shift}Tab` : null;
  // Off a Mac, Ctrl is the app's ⌘; on a Mac, Ctrl alone is the text field's.
  if (mod === (mac ? "meta" : "ctrl")) return installed ? `mod+${shift}${e.code}` : null;
  if (mod === "alt" && mac && !isTyping(e)) return `alt+${shift}${e.code}`;
  return null;
}

// The one modifier held besides Shift, or null for none or several.
function modifierOf(e: KeyboardEvent, mac: boolean): "meta" | "ctrl" | "alt" | null {
  const held = (["meta", "ctrl", "alt"] as const).filter((m) => e[`${m}Key`]);
  if (held.length !== 1) return null;
  return held[0] === "meta" && !mac ? null : held[0];
}

const CHORDS: Record<string, (tabs: TabsStore, count: number) => TabAction | null> = {
  Tab: (tabs) => () => tabs.cycle(1),
  "shift+Tab": (tabs) => () => tabs.cycle(-1),
  KeyT: (tabs) => () => void tabs.openHome(),
  "shift+KeyT": (tabs) => () => tabs.reopenClosed(),
  // One tab: ⌘W closes the window as it always did (the ⌥ twin is handled below).
  KeyW: (tabs, count) => (count > 1 ? () => tabs.close() : null),
};

/** The tab action for a key press, or null. */
export function tabShortcut(e: KeyboardEvent, tabCount: number): TabAction | null {
  const chord = chordOf(e, { installed: isInstalledApp(), mac: IS_MAC });
  if (!chord) return null;
  const tabs = getTabsStore();
  const at = chord.indexOf("+");
  const [mod, rest] = [chord.slice(0, at), chord.slice(at + 1)];
  const digit = /^Digit([1-9])$/.exec(rest);
  if (digit) return tabCount > 1 ? () => tabs.activateNumber(Number(digit[1])) : null;
  if (mod === "alt" && rest === "KeyW") return () => tabs.close();
  if (mod === "alt" && rest === "BracketLeft") return () => tabs.cycle(-1);
  if (mod === "alt" && rest === "BracketRight") return () => tabs.cycle(1);
  return CHORDS[rest]?.(tabs, tabCount) ?? null;
}

/** The tab shortcuts, registered once by the app shell. */
export function useTabShortcuts(): void {
  useEffect(() => {
    function onKey(e: KeyboardEvent): void {
      if (e.repeat || isModalOpen()) return;
      const action = tabShortcut(e, getTabsStore().tabs().length);
      if (!action) return;
      e.preventDefault();
      action();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
