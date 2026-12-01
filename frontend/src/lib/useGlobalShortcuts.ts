import { useEffect, useRef } from "react";
import type { Dispatch, SetStateAction } from "react";
import { isModalOpen } from "./openModal";
import { matchesShortcut } from "./shortcuts";
import { isTypingTarget } from "./typingTarget";
import { tabRoot, useIsActiveTab } from "./tabContext";
import { existingTabsStore } from "./tabsStore";

// Shell state the window-level shortcuts drive. Both setters are React state
// setters, so they're stable: the listener registers once, in the app shell.
// "n" and ⌘⇧K act on the active workspace.
export interface GlobalShortcutsDeps {
  setPaletteOpen: Dispatch<SetStateAction<boolean>>;
  setShortcutsOpen: Dispatch<SetStateAction<boolean>>;
  /** ⌘⇧K: open the IQ section, seeding the question with the selected text. */
  onAskIQ: (question: string) => void;
  /** "n": start a new item in the current section; a no-op where there is none. */
  onNew: () => void;
}

// The palette is a modal too, but ⌘⇧K is allowed to replace it.
const OTHER_MODAL = '[aria-modal="true"]:not([aria-labelledby="command-palette-input"])';
// Mirrors the backend's cap on a question (schemas/iq.py IQAskRequest).
const MAX_QUESTION = 4000;

// The composer textarea carries `data-composer`. With several on screen (agent
// session + start form) the first one that is actually visible wins, in the
// focused tab only (panes side by side each have theirs).
function focusComposer(): boolean {
  const root = tabRoot(existingTabsStore()?.active().id);
  const boxes = root.querySelectorAll<HTMLTextAreaElement>("textarea[data-composer]");
  for (const box of boxes) {
    if (box.disabled || box.getClientRects().length === 0) continue;
    box.focus();
    const end = box.value.length;
    box.setSelectionRange(end, end);
    return true;
  }
  return false;
}

function selectedText(): string {
  return (window.getSelection()?.toString() ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_QUESTION);
}

// Escape closes a workspace's mobile drawer. Kept apart from the shell's
// listener below: it is only attached while the drawer is open, so folding it
// into the always-on listener would change when (and in which order) it's
// registered.
export function useDrawerEscape(
  mobileNavOpen: boolean,
  setMobileNavOpen: Dispatch<SetStateAction<boolean>>,
): void {
  const tabActive = useIsActiveTab();
  useEffect(() => {
    if (!mobileNavOpen || !tabActive) return;
    function onKeyDown(e: KeyboardEvent): void {
      if (e.key === "Escape") setMobileNavOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileNavOpen, tabActive]);
}

export function useGlobalShortcuts(deps: GlobalShortcutsDeps): void {
  const { setPaletteOpen, setShortcutsOpen, onAskIQ, onNew } = deps;
  // The listener registers once; read the latest callback through a ref.
  const askRef = useRef(onAskIQ);
  askRef.current = onAskIQ;
  const newRef = useRef(onNew);
  newRef.current = onNew;

  // Global ⌘K / Ctrl+K toggles the command palette — a width-independent way to
  // jump to any section regardless of the sidebar's horizontal overflow. A bare
  // "/" opens it too (search-first, like GitHub), but only when the user isn't
  // typing and no other dialog owns the screen. ⌘⇧K / Ctrl+Shift+K asks IQ
  // instead, from anywhere — typing included, since it's a chord. The bare keys
  // "c" (focus the composer), "n" (new item) and "?" (shortcut list) follow the
  // same rules as "/": never while typing, never over a dialog.
  useEffect(() => {
    function onKey(e: KeyboardEvent): void {
      if (matchesShortcut("askIQ", e)) {
        e.preventDefault();
        if (isModalOpen(OTHER_MODAL)) return;
        setPaletteOpen(false);
        askRef.current(selectedText());
        return;
      }
      if (matchesShortcut("palette", e)) {
        e.preventDefault();
        setPaletteOpen((o) => !o);
        return;
      }
      if (matchesShortcut("paletteSlash", e)) {
        if (isTypingTarget(e)) return;
        // Any open modal (including the palette itself) keeps the key.
        if (isModalOpen()) return;
        e.preventDefault();
        setPaletteOpen(true);
        return;
      }
      if (e.repeat) return;
      const isHelp = matchesShortcut("help", e);
      const isComposer = matchesShortcut("focusComposer", e);
      const isNew = matchesShortcut("newItem", e);
      if (!isHelp && !isComposer && !isNew) return;
      if (isTypingTarget(e) || isModalOpen()) return;
      if (isHelp) {
        e.preventDefault();
        setShortcutsOpen(true);
      } else if (isNew) {
        e.preventDefault();
        newRef.current();
      } else if (focusComposer()) {
        // preventDefault keeps the "c" from being typed into the box.
        e.preventDefault();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
