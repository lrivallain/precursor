import { useEffect } from "react";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";

// Installed as an app (PWA), the window takes ⌘T, ⌘W, ⌘⇧T, ⌘1…9 and ⌃Tab. In
// a browser tab those stay the browser's, never overridden; the ⌥ twins work
// everywhere, outside text fields: ⌥T, ⌥W, ⌥⇧T, ⌥1…9, ⌥[ and ⌥]. Keys are
// read from `code`, since ⌥ changes the character a key types on a Mac.

function isInstalledApp(): boolean {
  return ["standalone", "window-controls-overlay", "minimal-ui"].some(
    (mode) => window.matchMedia?.(`(display-mode: ${mode})`).matches,
  );
}

function isTyping(e: KeyboardEvent): boolean {
  const el = e.target as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || !!el.closest?.(".monaco-editor");
}

type TabAction = () => void;

/** The chord as `<mod|alt>[+shift]+<code>`, or null when it can't be a tab shortcut. */
export function chordOf(e: KeyboardEvent, installed: boolean): string | null {
  const shift = e.shiftKey ? "shift+" : "";
  const browserKey = (e.metaKey || e.ctrlKey) && !e.altKey;
  if (browserKey && !installed) return null;
  if (e.ctrlKey && !e.metaKey && e.key === "Tab") return `ctrl+${shift}Tab`;
  if (browserKey) return `mod+${shift}${e.code}`;
  if (e.altKey && !e.metaKey && !e.ctrlKey && !isTyping(e)) return `alt+${shift}${e.code}`;
  return null;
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
  const chord = chordOf(e, isInstalledApp());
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
      if (e.repeat || document.querySelector('[aria-modal="true"]')) return;
      const action = tabShortcut(e, getTabsStore().tabs().length);
      if (!action) return;
      e.preventDefault();
      action();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
