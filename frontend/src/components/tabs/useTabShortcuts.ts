import { useEffect, useRef } from "react";
import { Emitter } from "../../lib/externalStore";
import { isModalOpen } from "../../lib/openModal";
import { IS_MAC, isInstalledApp, shortcutsWith, type ShortcutId } from "../../lib/shortcuts";
import { LEADER_TIMEOUT_MS, leaderStep, type LeaderAction } from "../../lib/tabLeader";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";
import { isTypingTarget } from "../../lib/typingTarget";

// Two ways to drive the tabs from the keyboard:
// - the `t` sequence (lib/tabLeader.ts), outside text fields, everywhere;
// - installed as an app (PWA), the window's own ⌘T, ⌘W, ⌘⇧T, ⌘1…9 and ⌃Tab
//   (Ctrl on Windows and Linux). In a browser tab those stay the browser's,
//   never overridden. Only ⌘ counts on a Mac, so ⌃T (transpose) and friends
//   keep working in text fields. Keys are read from `code`.


type TabAction = () => void;

export interface ShortcutContext {
  /** Running as an installed app (PWA), where the browser's tab keys are free. */
  installed: boolean;
  mac: boolean;
}

// A Latin letter by the character typed (on AZERTY, ⌘Z sits on KeyW and must
// stay undo); any other letter by its key (Ctrl+T on a Russian layout types
// "е" on KeyT); a digit by its key (AZERTY types digits with Shift).
function keyName(e: KeyboardEvent): string {
  if (/^[a-z]$/i.test(e.key)) return `Key${e.key.toUpperCase()}`;
  return /^(Key[A-Z]|Digit[0-9])$/.test(e.code) ? e.code : e.key;
}

/** The chord as `<mod|ctrl>+[shift+]<KeyX|DigitN|key>`, or null when it can't be a tab shortcut. */
export function chordOf(e: KeyboardEvent, { installed, mac }: ShortcutContext): string | null {
  if (!installed) return null;
  const mod = modifierOf(e, mac);
  const shift = e.shiftKey ? "shift+" : "";
  if (mod === "ctrl" && e.key === "Tab") return `ctrl+${shift}Tab`;
  // Off a Mac, Ctrl is the app's ⌘; on a Mac, Ctrl alone is the text field's.
  if (mod === (mac ? "meta" : "ctrl")) return `mod+${shift}${keyName(e)}`;
  return null;
}

// The one modifier held besides Shift, or null for none or several.
function modifierOf(e: KeyboardEvent, mac: boolean): "meta" | "ctrl" | null {
  const held = (["meta", "ctrl", "alt"] as const).filter((m) => e[`${m}Key`]);
  if (held.length !== 1 || held[0] === "alt") return null;
  return held[0] === "meta" && !mac ? null : held[0];
}

// What each of the installed app's chords does, by registry id (lib/shortcuts.ts holds the keys).
export const APP_TAB_ACTIONS: Partial<Record<ShortcutId, (tabs: TabsStore, count: number, digit: number) => TabAction | null>> = {
  appTabNext: (tabs) => () => tabs.cycle(1),
  appTabPrev: (tabs) => () => tabs.cycle(-1),
  appTabNew: (tabs) => () => void tabs.openHome(),
  appTabReopen: (tabs) => () => tabs.reopenClosed(),
  // One tab in one pane: ⌘W closes the window as it always did. Otherwise the
  // focused tab, and its pane with it when it was the pane's last.
  appTabClose: (tabs, count) => (count > 1 || tabs.panes().length > 1 ? () => tabs.close() : null),
  appTabGoto: (tabs, count, digit) => (count > 1 ? () => tabs.activateNumber(digit) : null),
};

const CHORD_IDS = new Map(shortcutsWith("chord").map(([id, chord]) => [chord, id]));

/** The installed app's tab action for a key press, or null. */
export function tabShortcut(e: KeyboardEvent, tabCount: number): TabAction | null {
  const chord = chordOf(e, { installed: isInstalledApp(), mac: IS_MAC });
  if (!chord) return null;
  const digit = /^mod\+Digit([1-9])$/.exec(chord);
  const id = CHORD_IDS.get(digit ? "mod+Digit" : chord);
  return (id && APP_TAB_ACTIONS[id]?.(getTabsStore(), tabCount, Number(digit?.[1] ?? 0))) || null;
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
      // With one tab there is nothing to go to (⌘K hides the command too).
      if (tabs.tabs().length > 1 || tabs.panes().length > 1) onPickTab();
      return;
    case "split":
      void tabs.split();
      return;
    case "focus":
      tabs.focusNeighbour(action.delta);
      return;
    case "move":
      tabs.moveSide(tabs.active().id, action.delta);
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
      // A held key repeats: holding `t` must not turn into `t t`.
      if (e.repeat) return;
      // Focus moved into a field or a dialog after `t`: the key is typed, not a command.
      if (isTypingTarget(e) || isModalOpen()) {
        if (armedAt != null) disarm();
        return;
      }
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
