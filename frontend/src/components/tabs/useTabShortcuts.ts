import { useEffect, useRef } from "react";
import { Emitter } from "../../lib/externalStore";
import { isModalOpen } from "../../lib/openModal";
import { LEADER_TIMEOUT_MS, leaderStep, type LeaderAction } from "../../lib/tabLeader";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";
import { isTypingTarget } from "../../lib/typingTarget";

// Two ways to drive the tabs from the keyboard:
// - the `t` sequence (lib/tabLeader.ts), outside text fields, everywhere;
// - installed as an app (PWA), the window's own ⌘T, ⌘W, ⌘⇧T, ⌘1…9 and ⌃Tab
//   (Ctrl on Windows and Linux). In a browser tab those stay the browser's,
//   never overridden. Only ⌘ counts on a Mac, so ⌃T (transpose) and friends
//   keep working in text fields. Keys are read from `code`.

function isInstalledApp(): boolean {
  return ["standalone", "window-controls-overlay", "minimal-ui"].some(
    (mode) => window.matchMedia?.(`(display-mode: ${mode})`).matches,
  );
}

const IS_MAC = typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform);

type TabAction = () => void;

export interface ShortcutContext {
  /** Running as an installed app (PWA), where the browser's tab keys are free. */
  installed: boolean;
  mac: boolean;
}

/** The chord as `<mod|ctrl>+[shift+]<code>`, or null when it can't be a tab shortcut. */
export function chordOf(e: KeyboardEvent, { installed, mac }: ShortcutContext): string | null {
  if (!installed) return null;
  const mod = modifierOf(e, mac);
  const shift = e.shiftKey ? "shift+" : "";
  if (mod === "ctrl" && e.key === "Tab") return `ctrl+${shift}Tab`;
  // Off a Mac, Ctrl is the app's ⌘; on a Mac, Ctrl alone is the text field's.
  if (mod === (mac ? "meta" : "ctrl")) return `mod+${shift}${e.code}`;
  return null;
}

// The one modifier held besides Shift, or null for none or several.
function modifierOf(e: KeyboardEvent, mac: boolean): "meta" | "ctrl" | null {
  const held = (["meta", "ctrl", "alt"] as const).filter((m) => e[`${m}Key`]);
  if (held.length !== 1 || held[0] === "alt") return null;
  return held[0] === "meta" && !mac ? null : held[0];
}

const CHORDS: Record<string, (tabs: TabsStore, count: number) => TabAction | null> = {
  "ctrl+Tab": (tabs) => () => tabs.cycle(1),
  "ctrl+shift+Tab": (tabs) => () => tabs.cycle(-1),
  "mod+KeyT": (tabs) => () => void tabs.openHome(),
  "mod+shift+KeyT": (tabs) => () => tabs.reopenClosed(),
  // One tab: ⌘W closes the window as it always did.
  "mod+KeyW": (tabs, count) => (count > 1 ? () => tabs.close() : null),
};

/** The installed app's tab action for a key press, or null. */
export function tabShortcut(e: KeyboardEvent, tabCount: number): TabAction | null {
  const chord = chordOf(e, { installed: isInstalledApp(), mac: IS_MAC });
  if (!chord) return null;
  const tabs = getTabsStore();
  const digit = /^mod\+Digit([1-9])$/.exec(chord);
  if (digit) return tabCount > 1 ? () => tabs.activateNumber(Number(digit[1])) : null;
  return CHORDS[chord]?.(tabs, tabCount) ?? null;
}

/** What a `t` sequence does. */
export function runLeaderAction(action: LeaderAction, tabs: TabsStore, onPickTab: () => void): void {
  switch (action.kind) {
    case "new":
      void tabs.openHome();
      return;
    case "close":
      tabs.close();
      return;
    case "reopen":
      tabs.reopenClosed();
      return;
    case "goto":
      tabs.activateNumber(action.n);
      return;
    case "cycle":
      tabs.cycle(action.delta);
      return;
    case "pick":
      onPickTab();
  }
}

/** Whether `t` was pressed and the next key is awaited (the hint reads it). */
export const leaderState = new (class extends Emitter {
  armed = false;
  set(armed: boolean): void {
    if (armed === this.armed) return;
    this.armed = armed;
    this.emit();
  }
})();

// The `t` sequence. Captured at the window, so the key after `t` never reaches
// the bare-key shortcuts (`n` would otherwise start a new item too).
function useLeaderSequence(onPickTab: () => void): void {
  const pickRef = useRef(onPickTab);
  pickRef.current = onPickTab;
  useEffect(() => {
    let armedAt: number | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const disarm = () => {
      armedAt = null;
      clearTimeout(timer);
      leaderState.set(false);
    };
    function onKey(e: KeyboardEvent): void {
      if (armedAt == null && (e.repeat || isTypingTarget(e) || isModalOpen())) return;
      const step = leaderStep(armedAt, e, Date.now());
      if (step.type === "pass") return;
      if (step.type === "arm") {
        armedAt = Date.now();
        clearTimeout(timer);
        timer = setTimeout(disarm, LEADER_TIMEOUT_MS);
        leaderState.set(true);
      } else {
        disarm();
        if (step.type === "cancel" && !step.consume) return;
        if (step.type === "action") runLeaderAction(step.action, getTabsStore(), pickRef.current);
      }
      e.preventDefault();
      e.stopPropagation();
    }
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      disarm();
    };
  }, []);
}

/** The tab shortcuts, registered once by the app shell. `onPickTab` opens "Go to tab…". */
export function useTabShortcuts(onPickTab: () => void): void {
  useLeaderSequence(onPickTab);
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
