// The installed app's tab chords (⌘T, ⌘W, ⌘⇧T, ⌘1…9, ⌃Tab; Ctrl on Windows
// and Linux), read from a key press. Pure: components/tabs/useTabShortcuts.ts
// runs them, and plugins' shortcuts leave them to core (lib/pluginShortcuts.ts).

import { IS_MAC, isInstalledApp, shortcutsWith, type ShortcutContext, type ShortcutId } from "./shortcuts";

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

const CHORD_IDS = new Map(shortcutsWith("chord").map(([id, chord]) => [chord, id]));

/** The installed app's chord a key press is, by registry id, with the digit of ⌘1…9. */
export function appChord(e: KeyboardEvent): { id: ShortcutId; digit: number } | null {
  const chord = chordOf(e, { installed: isInstalledApp(), mac: IS_MAC });
  if (!chord) return null;
  const digit = /^mod\+Digit([1-9])$/.exec(chord);
  const id = CHORD_IDS.get(digit ? "mod+Digit" : chord);
  return id ? { id, digit: Number(digit?.[1] ?? 0) } : null;
}

/** The installed app's tab shortcut a key press is (always null in a browser tab), even where it does nothing. */
export function appChordId(e: KeyboardEvent): ShortcutId | null {
  return appChord(e)?.id ?? null;
}
