/**
 * The tiles of the floating quick actions (`components/QuickActions.tsx`):
 * core's "New …" tiles and the ones plugins register (`registerQuickAction`),
 * merged into one list.
 */

import { Bot, FolderGit2, ListChecks, MessageSquare, MessagesSquare, Radio, Workflow } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { CoreSidebarMode } from "../components/Sidebar";
import type { OverlayHost, QuickActionPlugin } from "./plugins";

export type CreateSection = Exclude<CoreSidebarMode, "iq">;

/** A glyph's `[dark, light]` shades. */
export type TileColors = readonly [string, string];

/** A plugin's tile without `colors`: the app accent, which already follows the theme. */
export const DEFAULT_TILE_COLORS: TileColors = ["var(--accent)", "var(--accent)"];

/** One tile of the dock. `section` marks the tile of the section on screen. */
export type DockAction =
  | { kind: "core"; key: string; section: CreateSection; label: string; icon: LucideIcon; colors: TileColors }
  | {
      kind: "plugin";
      key: string;
      section: string;
      label: string;
      icon: QuickActionPlugin["icon"];
      colors: TileColors;
      plugin: QuickActionPlugin;
    };

type CoreAction = Extract<DockAction, { kind: "core" }>;

function core(section: CreateSection, label: string, icon: LucideIcon, colors: TileColors): CoreAction {
  return { kind: "core", key: section, section, label, icon, colors };
}

// Listed from the far end of the dock to the launcher. Glyph colours are the section's 400 (dark) / 600 (light) shades.
export const CORE_ACTIONS: readonly CoreAction[] = [
  core("workspaces", "New workspace", FolderGit2, ["#fbbf24", "#d97706"]),
  core("workflows", "New workflow", Workflow, ["#818cf8", "#4f46e5"]),
  core("steps", "New plan", ListChecks, ["#2dd4bf", "#0d9488"]),
  core("live", "New live session", Radio, ["#fb7185", "#e11d48"]),
  core("agents", "New agent", Bot, ["#a78bfa", "#7c3aed"]),
  core("topics", "New topic", MessagesSquare, ["#38bdf8", "#0284c7"]),
  core("chats", "New chat", MessageSquare, ["#34d399", "#059669"]),
];

/**
 * The dock's tiles, from its far end to the launcher. Plugins' tiles come
 * first, in the order given (their sections' order), so core's keep their
 * places and "New chat" stays next to the launcher.
 */
export function dockActions(opts: {
  agentsEnabled: boolean;
  liveEnabled: boolean;
  plugins: readonly QuickActionPlugin[];
}): DockAction[] {
  const plugins = opts.plugins.map(
    (plugin): DockAction => ({
      kind: "plugin",
      key: `plugin:${plugin.id}`,
      section: plugin.id,
      label: plugin.label,
      icon: plugin.icon,
      colors: plugin.colors ?? DEFAULT_TILE_COLORS,
      plugin,
    }),
  );
  const cores = CORE_ACTIONS.filter(
    ({ section }) =>
      (opts.liveEnabled || section !== "live")
      && (opts.agentsEnabled || (section !== "agents" && section !== "workflows")),
  );
  return [...plugins, ...cores];
}

/** Run a plugin's tile; a throw or a rejected promise is logged and goes no further. */
export function runQuickAction(plugin: QuickActionPlugin, host: OverlayHost): void {
  const fail = (error: unknown) => {
    console.error(`Precursor: plugin quick action "${plugin.id}" failed`, error);
  };
  try {
    const result = plugin.run(host);
    if (result instanceof Promise) result.catch(fail);
  } catch (error) {
    fail(error);
  }
}
