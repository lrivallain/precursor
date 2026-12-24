// The quick prompt's pure rules: which instance it opens on, what a key does,
// what the bar says, and why Agent mode isn't available.
import { LOGO_COLOR } from "../lib/instanceIdentity";
import { logoColor } from "../manager/instanceState";
import type { InstanceContext, Mode, QuickInstance, QuickSnapshot } from "./bridge";

/** The plain logo's colour: `default`'s. */
export const BRAND = LOGO_COLOR;

/** The instance the bar opens on: the remembered one, else the first. */
export function initialInstance(snapshot: QuickSnapshot): QuickInstance | null {
  return snapshot.instances.find((i) => i.name === snapshot.instance) ?? snapshot.instances[0] ?? null;
}

/** The colour of the bar for `instance`: its own, or the brand's for `default`. */
export function accentOf(instance: QuickInstance | null): string {
  return (instance && logoColor(instance)) || BRAND;
}

export interface KeyPress {
  key: string;
  code: string;
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  isComposing?: boolean;
  keyCode?: number;
}

/**
 * An input method is composing: its Enter or Escape belongs to the candidate.
 * WebKit reports the key that confirms one as keyCode 229, composing or not.
 */
export function composing(e: Pick<KeyPress, "isComposing" | "keyCode">): boolean {
  return Boolean(e.isComposing) || e.keyCode === 229;
}

/** The key press of a React event: only its native event knows about composition. */
export function pressOf(e: { nativeEvent: KeyPress }): KeyPress {
  return e.nativeEvent;
}

export type KeyAction =
  | { type: "send"; open: boolean }
  | { type: "newline" }
  | { type: "escape" }
  | { type: "toggle-mode" }
  | { type: "instance"; index: number };

/**
 * What a key press in the prompt does; null leaves it to the text area. As in
 * the main composer: Enter sends, Shift+Enter or Alt+Enter starts a new line.
 */
export function keyAction(e: KeyPress, mac: boolean): KeyAction | null {
  if (composing(e)) return null;
  const command = mac ? e.metaKey : e.ctrlKey;
  if (e.key === "Enter") return enterAction(e, command);
  if (e.key === "Escape") return { type: "escape" };
  if (e.key === "Tab" && !e.shiftKey && !e.altKey && !command) return { type: "toggle-mode" };
  const digit = /^Digit([1-9])$/.exec(e.code);
  if (digit && command && !e.altKey && !e.shiftKey) return { type: "instance", index: Number(digit[1]) - 1 };
  return null;
}

function enterAction(e: KeyPress, command: boolean): KeyAction | null {
  if (e.shiftKey) return null;
  if (e.altKey) return { type: "newline" };
  // What it starts opens, unless the command key keeps it in the background.
  return { type: "send", open: !command };
}

/** The text area's placeholder. */
export function placeholder(mode: Mode, instance: QuickInstance | null): string {
  const where = instance ? ` on ${instance.label}` : "";
  return mode === "agent" ? `A task for an agent${where}…` : `New chat${where}…`;
}

/** Why Agent mode can't be used on this instance, or "" when it can (or can't be known yet). */
export function agentBlocker(instance: QuickInstance | null, context: InstanceContext | null): string {
  if (!instance || !context?.running) return "";
  return context.agents_enabled ? "" : `Agents mode is off on ${instance.label}: turn it on in its Settings.`;
}

/** The busy line while sending: a stopped instance starts first. */
export function sendingLabel(instance: QuickInstance | null): string {
  return instance?.state === "stopped" ? `Starting ${instance.label}…` : "Sending…";
}

/** The ⌘1-9 hint of the instance at `index`, or "" past the ninth. */
export function digitHint(index: number, mac: boolean): string {
  return index < 9 ? `${mac ? "⌘" : "Ctrl+"}${index + 1}` : "";
}
