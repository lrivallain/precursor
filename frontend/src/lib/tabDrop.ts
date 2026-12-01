import { newPaneSite, paneOf, type PanesState } from "./panes";
import type { Tab } from "./tabs";
import { DragGroup, type DropSide } from "./useDragReorder";

/** The tab being dragged, shared by every pane's tab bar and the edge zones. */
export const tabDrag = new DragGroup<string>();

/**
 * Where a tab dropped before or after `targetId` lands in a pane's list,
 * counted without the dragged tab (as `moveTab` counts it), whether it comes
 * from this pane or another.
 */
export function barDropIndex(tabs: readonly Tab[], dragId: string, targetId: string, side: DropSide): number {
  const rest = tabs.filter((t) => t.id !== dragId);
  return rest.findIndex((t) => t.id === targetId) + (side === "after" ? 1 : 0);
}

/**
 * Which edges of the main area take a dragged tab as a new pane: only where
 * the pane it would halve is wide enough (`canSplit`), and not where the drop
 * changes nothing (a pane's only tab dropped on its own edge).
 */
export function edgeZones(
  st: PanesState,
  tabId: string | null,
  canSplit: (paneId: string) => boolean,
): { left: boolean; right: boolean } {
  const from = tabId ? paneOf(st, tabId) : undefined;
  const ok = (to: "edge-left" | "edge-right") => {
    const site = from && newPaneSite(st, from, to);
    return !!site && canSplit(site.beside);
  };
  return { left: ok("edge-left"), right: ok("edge-right") };
}
