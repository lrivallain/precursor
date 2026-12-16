/**
 * Frontend plugin registry.
 *
 * Backend plugins describe their contributions via `/api/plugins`; the SPA
 * looks each one up here. Two contracts live side by side:
 *
 * - **Sections** (`kind: "section"`) — a plugin owns a whole surface: an entry
 *   in the sidebar rail, a card on the home screen, a command-palette entry and
 *   a top-level route. Core renders the section's own components and knows
 *   nothing else about it.
 *   [`precursor-kanban`](https://github.com/lrivallain/precursor-kanban) is the
 *   reference implementation.
 * - **Extensions** (any other `kind`) — a component mounted into a named slot.
 *
 * A descriptor and a registration must agree on `id`: the backend decides
 * whether a section exists at all (it only appears if its Python package is
 * installed), while the frontend half supplies the icon, palette and React
 * components. Registering without a matching descriptor renders nothing.
 */

import type { ComponentType, ReactNode } from "react";
import { Emitter } from "./externalStore";
import type { PluginDescriptor, Settings } from "./types";
import type { SectionColor } from "./sections";

/* -------------------------------------------------------------------------- */
/* Slot extensions                                                             */
/* -------------------------------------------------------------------------- */

export type ExtensionProps = {
  descriptor: PluginDescriptor;
};

type Renderer = ComponentType<ExtensionProps>;

const renderers = new Map<string, Renderer>();

export function registerRenderer(kind: string, renderer: Renderer): void {
  renderers.set(kind, renderer);
}

export function getRenderer(kind: string): Renderer | undefined {
  return renderers.get(kind);
}

export function pluginsForSlot(
  descriptors: PluginDescriptor[],
  slot: string,
): PluginDescriptor[] {
  return descriptors.filter((d) => d.slot === slot);
}

/* -------------------------------------------------------------------------- */
/* Sections                                                                    */
/* -------------------------------------------------------------------------- */

/** Descriptor `kind` + `slot` a backend section contributes. */
export const SECTION_KIND = "section";
export const SECTION_SLOT = "app.section";

/** Descriptor `kind` + `slot` for a plugin's page in the Settings modal. */
export const SETTINGS_PAGE_KIND = "settings-page";
export const SETTINGS_PAGE_SLOT = "settings.tabs";

/**
 * The host services a section gets. Everything a plugin needs from core goes
 * through here, so the two never reach into each other's internals.
 */
export interface SectionHost {
  /** Path segments *after* the section root: `/kanban/4-board` → `["4-board"]`. */
  segments: string[];
  /** Current URL hash, without the leading `#` (empty when absent). */
  hash: string;
  /**
   * Rewrite the section-relative URL. `push` adds a history entry (a genuine
   * navigation); the default replaces it, for state the user didn't explicitly
   * navigate to.
   */
  navigate: (segments: string[], hash?: string, opts?: { push?: boolean }) => void;
  /** Leave the section and open a Precursor topic. */
  openTopic: (topicId: number) => void;
  /**
   * Leave the section and open a chat, or an agent (by its numeric id).
   * Added without an API bump, so call them as `host.openChat?.(…)` and
   * `host.openAgent?.(…)` to keep working on older hosts.
   */
  openChat: (chatId: number) => void;
  openAgent: (agentId: number) => void;
  /**
   * Open the Settings modal, on a plugin's own page when one is named.
   *
   * Pass the settings-page id (usually the plugin's own); the host handles
   * addressing it, so a plugin never has to know how tabs are keyed. With no
   * argument it opens the Plugins list.
   */
  openSettings: (pluginPageId?: string) => void;
  /**
   * Name the item the section has open, for the browser tab title
   * (`<title> · <section label> · Precursor`). Pass `null` to fall back to the
   * section label; core forgets it when the user leaves the section. Added
   * without an API bump, so call it as `host.setPageTitle?.(…)` to keep
   * working on older hosts.
   */
  setPageTitle: (title: string | null) => void;
  /** App settings, or `null` while they load. */
  settings: Settings | null;
}

export interface SectionIconProps {
  size?: number;
  className?: string;
}

export interface SectionPlugin {
  /**
   * Must match the backend descriptor's `id`. It doubles as the section's
   * top-level URL segment (`/<id>`), so keep it URL-safe.
   */
  id: string;
  /** Sidebar rail + home card label. */
  label: string;
  icon: ComponentType<SectionIconProps>;
  /** Home card blurb. */
  description: string;
  /** Home card call-to-action, e.g. "Open board". */
  openLabel: string;
  /** Extra command-palette search terms. */
  keywords?: string;
  /**
   * Label for the header "New …" action. Omit for a section with no create
   * flow — core then hides the "+" affordance entirely. Pair it with `onNew`,
   * which is what the button actually does.
   */
  newLabel?: string;
  /**
   * Run the section's "New …" action. Core owns the button (so every section's
   * sits in the same place and wears the section's own tint) and the section
   * owns what it means.
   */
  onNew?: (host: SectionHost) => void;
  /** Tailwind class tokens for the section's colour scheme. */
  colors: SectionColor;
  /** `--section-accent` in light / dark, injected as a stylesheet on register. */
  accent: { light: string; dark: string };
  /**
   * Optional wrapper mounted around the workspace showing the section: its
   * sidebar, header title, main pane and the workspace's dialogs. Sections
   * whose sidebar and main panes share state put their context provider here,
   * since the two are rendered into different subtrees. App-wide surfaces (the
   * command palette, settings and archive panels) are outside it.
   */
  Provider?: ComponentType<{ host: SectionHost; children: ReactNode }>;
  /** Rendered in the sidebar body (the section's own list / picker). */
  Sidebar: ComponentType<{ host: SectionHost }>;
  /** Rendered as the main content pane. */
  Main: ComponentType<{ host: SectionHost }>;
  /** Rendered as the header title; falls back to `label`. */
  Title?: ComponentType<{ host: SectionHost }>;
}

// Replaced, never mutated, on every change: the map itself is the snapshot
// `useSyncExternalStore` compares, so a reader re-resolves only when it moved.
let sections: ReadonlyMap<string, SectionPlugin> = new Map();

/**
 * Emits when a section is registered or updated, for the readers of its labels
 * (the sidebar, home cards, palette and tab titles) to re-read them.
 */
export const sectionChanges = new Emitter();

/** The registered sections, as of now. A new map after each change. */
export function registeredSections(): ReadonlyMap<string, SectionPlugin> {
  return sections;
}

/** The fields of a section a plugin may change after registering it. */
export type SectionLabels = Pick<
  SectionPlugin,
  "label" | "description" | "openLabel" | "keywords" | "newLabel"
>;

const SECTION_LABEL_KEYS = ["label", "description", "openLabel", "keywords", "newLabel"] as const;

// `resolveSections` runs on every settings/descriptor change, so the warning
// below has to fire once per section rather than once per render (and a
// shortcut's collision once, not on every key press).
const warned = new Set<string>();

/** `console.warn` the message the first time `key` is seen. */
export function warnOnce(key: string, message: string): void {
  if (warned.has(key)) return;
  warned.add(key);
  console.warn(message);
}

/**
 * Call a plugin's callback; a throw or a rejected promise is logged as
 * `Precursor: <what> failed` and goes no further.
 */
export function runGuarded(what: string, fn: () => unknown): void {
  const fail = (error: unknown) => console.error(`Precursor: ${what} failed`, error);
  try {
    void Promise.resolve(fn()).catch(fail);
  } catch (error) {
    fail(error);
  }
}

/**
 * Register a section implementation. Call once at module scope from the
 * plugin's entry file; `frontend/src/plugins/index.ts` imports them all.
 */
export function registerSection(section: SectionPlugin): void {
  sections = new Map(sections).set(section.id, section);
  injectSectionAccent(section);
  sectionChanges.emit();
}

/**
 * Change how a registered section is labelled, e.g. when its name is a user
 * setting. Only the fields of `patch` that hold a value change; the sidebar,
 * home card, palette and tab titles follow in every tab. An id nothing
 * registered is ignored with a warning. Added without an API bump, so call it
 * as `host.updateSection?.(…)` to keep working on older hosts.
 */
export function updateSection(id: string, patch: Partial<SectionLabels>): void {
  const current = sections.get(id);
  if (current == null) {
    console.warn(`Precursor: updateSection("${id}") ignored: no section is registered with that id.`);
    return;
  }
  const next = { ...current, ...definedFields(patch, SECTION_LABEL_KEYS) };
  if (SECTION_LABEL_KEYS.every((key) => next[key] === current[key])) return;
  sections = new Map(sections).set(id, next);
  sectionChanges.emit();
}

/** The `keys` of `patch` that hold a value, so a stray `undefined` (or a blank name) keeps the field. */
function definedFields<T extends object, K extends keyof T>(patch: Partial<T>, keys: readonly K[]): Partial<T> {
  const out: Partial<T> = {};
  for (const key of keys) {
    if (patch[key] !== undefined && !isBlankLabel(key, patch[key])) out[key] = patch[key];
  }
  return out;
}

// A blank name would empty the rail entry, the tab and the card: keep the old one.
function isBlankLabel(key: PropertyKey, value: unknown): boolean {
  return (key === "label" || key === "openLabel") && typeof value === "string" && !value.trim();
}

export function getSection(id: string): SectionPlugin | undefined {
  return sections.get(id);
}

/**
 * Resolve the descriptors the backend published into registered sections,
 * ordered by the backend's `config.order`. A descriptor with no registration is
 * dropped.
 *
 * A registered section always resolves. Sections used to be able to gate
 * themselves on app state and hide until it was satisfied, which made an
 * installed, enabled plugin silently absent — the section is a better place to
 * explain what is missing than the sidebar is to omit it.
 */
export function resolveSections(
  descriptors: PluginDescriptor[] | null,
  registry: ReadonlyMap<string, SectionPlugin> = sections,
): SectionPlugin[] {
  if (!descriptors) return [];
  return descriptors
    .filter((d) => d.kind === SECTION_KIND && d.slot === SECTION_SLOT)
    .map((d) => ({ descriptor: d, section: registry.get(d.id) }))
    .filter((x) => {
      if (x.section == null) {
        // The backend advertised a section nothing registered — almost always a
        // plugin whose frontend bundle is missing from its package. Say so here
        // too; Settings → Plugins explains it, but the console is where someone
        // debugging a vanished section usually looks first.
        warnOnce(
          x.descriptor.id,
          `Precursor: plugin "${x.descriptor.plugin_id}" advertises the section ` +
            `"${x.descriptor.id}" but no implementation is registered. Its frontend ` +
            `bundle is probably missing from its package (reinstall or upgrade it).`,
        );
        return false;
      }
      return true;
    })
    .filter(
      (x): x is { descriptor: PluginDescriptor; section: SectionPlugin } =>
        x.section != null,
    )
    .sort((a, b) => sectionOrder(a.descriptor) - sectionOrder(b.descriptor))
    .map((x) => x.section);
}

function sectionOrder(descriptor: PluginDescriptor): number {
  const order = descriptor.config?.order;
  return typeof order === "number" ? order : 100;
}

/**
 * Publish `--section-accent` for a section as a real stylesheet rule.
 *
 * The variable has to resolve differently under `.dark`, which an inline style
 * can't express, and Tailwind only emits class names it can find in source — so
 * a plugin's accent is injected once at registration instead.
 */
function injectSectionAccent(section: SectionPlugin): void {
  if (typeof document === "undefined") return;
  const id = `section-accent-${section.id}`;
  // A repeat registration may bring a new accent: rewrite the rule in place.
  let style = document.getElementById(id);
  if (style == null) {
    style = document.createElement("style");
    style.id = id;
    document.head.append(style);
  }
  style.textContent =
    `.section-${section.id} { --section-accent: ${section.accent.light}; }\n` +
    `.dark .section-${section.id} { --section-accent: ${section.accent.dark}; }`;
}

/* -------------------------------------------------------------------------- */
/* Settings pages                                                             */
/* -------------------------------------------------------------------------- */

/**
 * A plugin's own page in the Settings modal, listed under a "Plugins" group.
 *
 * Its values are stored as one opaque JSON blob per plugin
 * (`/api/plugins/installed/<id>/settings`), so a plugin never has to add fields
 * to core's settings schema — and two plugins can't collide.
 */
export interface SettingsPagePlugin {
  /** Must match the backend descriptor's id; also the storage namespace. */
  id: string;
  label: string;
  icon: ComponentType<SectionIconProps>;
  /** The panel body. Owns its own loading, saving and validation. */
  Component: ComponentType<Record<string, never>>;
}

// Replaced on every change, like `sections`.
let settingsPages: ReadonlyMap<string, SettingsPagePlugin> = new Map();

/** Emits when a settings page is registered or renamed, for the Settings tab list. */
export const settingsPageChanges = new Emitter();

/** The registered settings pages, as of now. A new map after each change. */
export function registeredSettingsPages(): ReadonlyMap<string, SettingsPagePlugin> {
  return settingsPages;
}

/** Register a settings panel. Call at module scope from the plugin's entry. */
export function registerSettingsPage(page: SettingsPagePlugin): void {
  settingsPages = new Map(settingsPages).set(page.id, page);
  settingsPageChanges.emit();
}

/**
 * Rename a registered settings page in the Settings tab list. An id nothing
 * registered is ignored with a warning. Added without an API bump, so call it
 * as `host.updateSettingsPage?.(…)` to keep working on older hosts.
 */
export function updateSettingsPage(id: string, patch: Partial<Pick<SettingsPagePlugin, "label">>): void {
  const current = settingsPages.get(id);
  if (current == null) {
    console.warn(`Precursor: updateSettingsPage("${id}") ignored: no settings page is registered with that id.`);
    return;
  }
  if (patch.label === undefined || !patch.label.trim() || patch.label === current.label) return;
  settingsPages = new Map(settingsPages).set(id, { ...current, label: patch.label });
  settingsPageChanges.emit();
}

export function getSettingsPage(id: string): SettingsPagePlugin | undefined {
  return settingsPages.get(id);
}

/**
 * Settings pages the backend published *and* the frontend registered, ordered
 * by the backend's `config.order`.
 *
 * Unlike sections these aren't gated on app state: a plugin whose configuration
 * is incomplete is exactly the plugin whose settings you need to reach.
 */
export function resolveSettingsPages(
  descriptors: PluginDescriptor[] | null,
  registry: ReadonlyMap<string, SettingsPagePlugin> = settingsPages,
): SettingsPagePlugin[] {
  if (!descriptors) return [];
  return descriptors
    .filter((d) => d.kind === SETTINGS_PAGE_KIND && d.slot === SETTINGS_PAGE_SLOT)
    .map((d) => ({ descriptor: d, page: registry.get(d.id) }))
    .filter(
      (x): x is { descriptor: PluginDescriptor; page: SettingsPagePlugin } =>
        x.page != null,
    )
    .sort((a, b) => sectionOrder(a.descriptor) - sectionOrder(b.descriptor))
    .map((x) => x.page);
}

/**
 * What an overlay, a quick action and a composer strip or action get from
 * core: where the user is, and ways to take them elsewhere in the app.
 */
export interface OverlayHost {
  /**
   * The section on screen in the focused tab (a core mode or a plugin section
   * id). For a composer strip or action, the section of the view it sits in.
   */
  activeSection: string;
  /** Open a section in the focused tab (the plugin's own, typically). */
  openSection: (id: string) => void;
  /**
   * Open a topic, a chat or an agent (by its numeric id) in the focused tab,
   * which switches section, or bring up the tab already showing it. Added
   * without an API bump (#663), so call them as `host.openTopic?.(…)` to keep
   * working on older hosts.
   */
  openTopic: (topicId: number) => void;
  openChat: (chatId: number) => void;
  openAgent: (agentId: number) => void;
}

/**
 * A small app-wide surface a plugin keeps on screen whatever the user is
 * looking at: a floating mini player, a status chip. Mounted once per window,
 * so it survives navigation, tab switches and its section unmounting.
 */
export interface OverlayPlugin {
  /** The plugin's section id: the overlay shows only while that section is enabled. */
  id: string;
  /** Renders nothing when it has nothing to show. Keep it small and out of the way. */
  Component: ComponentType<{ host: OverlayHost }>;
}

const overlays = new Map<string, OverlayPlugin>();

/** Register an overlay. Call at module scope from the plugin's entry. */
export function registerOverlay(overlay: OverlayPlugin): void {
  overlays.set(overlay.id, overlay);
}

/** The registered overlays whose section is enabled, in the sections' order. */
export function resolveOverlays(enabledSectionIds: string[]): OverlayPlugin[] {
  return bySection(overlays, enabledSectionIds);
}

/** A plugin's tile in the floating quick actions (the dock of "New …" tiles). */
export interface QuickActionPlugin {
  /** The plugin's section id: the tile shows only while that section is enabled. */
  id: string;
  /** The tile's label, e.g. "New voice session". */
  label: string;
  icon: ComponentType<SectionIconProps>;
  /** The glyph's `[dark, light]` shades; the app accent when omitted. */
  colors?: readonly [string, string];
  /** Runs on click or keyboard activation. A throw (or a rejection) is logged, never raised. */
  run: (host: OverlayHost) => void | Promise<void>;
}

// One entry per registration, so an old unregister can tell it was replaced
// even when the same action object was registered again.
const quickActions = new Map<string, { action: QuickActionPlugin }>();

/** Emits when a quick action is registered or unregistered, for the dock to re-read them. */
export const quickActionChanges = new Emitter();

/**
 * Add a tile to the floating quick actions. Returns a function that removes it
 * again (a no-op once another registration replaced it).
 */
export function registerQuickAction(action: QuickActionPlugin): () => void {
  const entry = { action };
  quickActions.set(action.id, entry);
  quickActionChanges.emit();
  return () => {
    if (quickActions.get(action.id) !== entry) return;
    quickActions.delete(action.id);
    quickActionChanges.emit();
  };
}

/** The registered quick actions whose section is enabled, in the sections' order. */
export function resolveQuickActions(enabledSectionIds: string[]): QuickActionPlugin[] {
  return bySection(quickActions, enabledSectionIds).map((entry) => entry.action);
}

function bySection<T>(registry: Map<string, T>, sectionIds: string[]): T[] {
  return sectionIds.map((id) => registry.get(id)).filter((x): x is T => x != null);
}
