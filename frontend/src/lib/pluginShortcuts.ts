/**
 * Plugins' app-wide keyboard shortcuts (`registerShortcut`). Core's own stay
 * in `lib/shortcuts.ts`; this module holds the plugins' beside them, picks the
 * one a key press runs (core always wins), and builds their groups for the
 * help. The window's one listener is `usePluginShortcuts`, in `AppShell`.
 */

import { Emitter } from "./externalStore";
import { getSection, runGuarded, warnOnce, type OverlayHost, type SectionPlugin } from "./plugins";
import { coreShortcutFor, keyCap, type KeyLike, type ShortcutGroup, type ShortcutId } from "./shortcuts";
import { appChordId } from "./tabChords";
import { leaderStep } from "./tabLeader";

/**
 * Where a plugin's shortcut applies:
 * - `"anywhere"` (the default), for a chord with ⌘/Ctrl or Alt: it fires while
 *   typing too. A bare key given this scope is treated as `"not-typing"`.
 * - `"not-typing"`, for a bare key: skipped while the focus is in a text field.
 */
export type ShortcutScope = "anywhere" | "not-typing";

export interface PluginShortcut {
  /**
   * `<plugin id>.<name>`, e.g. `jarvis.talk`. The part before the dot names
   * the plugin: its section's label titles the help group, and the shortcut
   * works only while that section is enabled (when the plugin has one).
   */
  id: string;
  /** Key caps for the help, as core's (`["Mod", "Shift", "J"]`, `["Space"]`). */
  keys: string[];
  /** The help's line. */
  description: string;
  /** Whether a key press is this shortcut's; `modKey` and `bareKey` build the usual ones. */
  matches: (e: KeyboardEvent) => boolean;
  scope?: ShortcutScope;
  /**
   * Runs in the focused tab, never with a dialog open. Gets the overlay host
   * and the key press (to wait for its `keyup`, say). A held key's repeats
   * don't run it again. A throw or a rejection is logged, never raised.
   */
  run: (host: OverlayHost, e: KeyboardEvent) => void | Promise<void>;
}

// One entry per registration, so an old unregister can tell it was replaced.
const shortcuts = new Map<string, { shortcut: PluginShortcut }>();

/** Emits when a shortcut is registered or unregistered, for the help to re-read them. */
export const pluginShortcutChanges = new Emitter();

/**
 * Add an app-wide keyboard shortcut. Returns a function that removes it again
 * (a no-op once another registration with the same id replaced it).
 */
export function registerShortcut(shortcut: PluginShortcut): () => void {
  const entry = { shortcut };
  shortcuts.set(shortcut.id, entry);
  pluginShortcutChanges.emit();
  return () => {
    if (shortcuts.get(shortcut.id) !== entry) return;
    shortcuts.delete(shortcut.id);
    pluginShortcutChanges.emit();
  };
}

/** The registered shortcuts, in registration order. */
export function pluginShortcuts(): PluginShortcut[] {
  return [...shortcuts.values()].map((entry) => entry.shortcut);
}

/** The plugin a shortcut belongs to: its id up to the first dot. */
export function pluginOf(shortcut: Pick<PluginShortcut, "id">): string {
  return shortcut.id.split(".", 1)[0];
}

/** The sections that decide which shortcuts apply and how the help names them. */
export interface ShortcutSections {
  /** The enabled sections, in their order. */
  enabled: readonly Pick<SectionPlugin, "id" | "label">[];
  /** Whether a plugin id is a registered section (enabled or not). */
  isSection?: (id: string) => boolean;
}

const registeredSection = (id: string) => getSection(id) != null;

/** Whether a shortcut applies: its plugin has no section, or an enabled one. */
export function isShortcutActive(shortcut: PluginShortcut, sections: ShortcutSections): boolean {
  const plugin = pluginOf(shortcut);
  if (sections.enabled.some((s) => s.id === plugin)) return true;
  return !(sections.isSection ?? registeredSection)(plugin);
}

function matchesSafely(shortcut: PluginShortcut, e: KeyboardEvent): boolean {
  try {
    return shortcut.matches(e) === true;
  } catch (error) {
    warnOnce(`shortcut-matches:${shortcut.id}`, `Precursor: plugin shortcut "${shortcut.id}" failed to match a key press: ${String(error)}`);
    return false;
  }
}

const isChord = (e: KeyLike) => e.metaKey || e.ctrlKey || e.altKey;

/**
 * The core shortcut that owns a key press, or null: one with a matcher, and
 * the keys core reads without one: Escape (dialogs, menus, panels), `t` (the
 * tab sequence) and, installed as an app, its tab chords (⌘T, ⌘W, ⌘1…9, ⌃Tab).
 */
export function reservedCoreKey(e: KeyboardEvent): ShortcutId | null {
  // Core's Escape handlers (dialogs, panels, a rewind) read the key whatever else is held.
  if (e.key === "Escape") return "escape";
  if (leaderStep(null, e, 0).type === "arm") return "tabNew";
  return coreShortcutFor(e) ?? appChordId(e);
}

/** What the picker needs to know about where a key press lands. */
export interface ShortcutTarget {
  /** In a text field (`isTypingTarget`). */
  typing: boolean;
  /** On a control Space and Enter activate (`isControlTarget`). */
  onControl?: boolean;
  sections: ShortcutSections;
}

/**
 * The plugin shortcut a key press runs, or null. Collisions are found on the
 * key press itself (`matches` is code, so they can't be found at registration):
 * - a key core owns (`reservedCoreKey`) is core's; every plugin shortcut
 *   matching it is skipped, with a warning once;
 * - two plugin shortcuts matching the same key: the one registered first keeps
 *   it, the other is skipped, with a warning once.
 * Then where it lands: a `not-typing` shortcut (or a bare key) is skipped while
 * typing, and a bare Space or Enter on a focused button, link or row is the control's.
 */
export function pluginShortcutFor(e: KeyboardEvent, list: readonly PluginShortcut[], ctx: ShortcutTarget): PluginShortcut | null {
  const hits = list.filter((s) => isShortcutActive(s, ctx.sections) && matchesSafely(s, e));
  if (hits.length === 0) return null;
  const core = reservedCoreKey(e);
  if (core) {
    for (const s of hits)
      warnOnce(`shortcut-core:${s.id}:${core}`, `Precursor: plugin shortcut "${s.id}" collides with the app's "${core}" shortcut and is skipped.`);
    return null;
  }
  const [first, ...others] = hits;
  for (const s of others)
    warnOnce(`shortcut-plugin:${s.id}:${first.id}`, `Precursor: plugin shortcut "${s.id}" collides with "${first.id}", registered first, and is skipped.`);
  const skipWhileTyping = first.scope === "not-typing" || !isChord(e);
  if (ctx.typing && skipWhileTyping) return null;
  if (ctx.onControl && !isChord(e) && (e.key === " " || e.key === "Enter")) return null;
  return first;
}

/** Run a shortcut; a throw or a rejected promise is logged and goes no further. */
export function runPluginShortcut(shortcut: PluginShortcut, host: OverlayHost, e: KeyboardEvent): void {
  runGuarded(`plugin shortcut "${shortcut.id}"`, () => shortcut.run(host, e));
}

/**
 * The help's groups of plugin shortcuts: one per plugin, titled with its
 * section's label (else its id), in the sections' order, then plugins without
 * a section in the order they first registered. Inactive ones are left out.
 */
export function pluginShortcutGroups(
  list: readonly PluginShortcut[],
  sections: ShortcutSections,
  mac: boolean,
): ShortcutGroup<string>[] {
  const byPlugin = new Map<string, PluginShortcut[]>();
  for (const s of list) {
    if (!isShortcutActive(s, sections)) continue;
    const plugin = pluginOf(s);
    byPlugin.set(plugin, [...(byPlugin.get(plugin) ?? []), s]);
  }
  const rank = (plugin: string) => {
    const i = sections.enabled.findIndex((s) => s.id === plugin);
    return i < 0 ? sections.enabled.length : i;
  };
  // A stable sort: plugins without a section keep their registration order.
  return [...byPlugin.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([plugin, entries]) => ({
      title: sections.enabled.find((s) => s.id === plugin)?.label ?? plugin,
      entries: entries.map((s) => ({ id: s.id, keys: s.keys.map((k) => keyCap(k, mac)), description: s.description })),
    }));
}
