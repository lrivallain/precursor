import { moveToPane, newPaneSite, paneOf, type PanesState } from "./panes";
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

const PREVIEW_ID = "\u0000preview";

/**
 * The share of the row (0 to 1) the new pane takes when a tab drops on an
 * edge: the move itself, played on a copy, so the highlight matches where the
 * tab lands (a closing source pane's width included). 0 when it can't move.
 */
export function edgeShare(st: PanesState, tabId: string, edge: "left" | "right"): number {
  const next = moveToPane(st, tabId, edge === "left" ? "edge-left" : "edge-right", PREVIEW_ID, 0);
  const total = next.panes.reduce((sum, p) => sum + p.size, 0);
  const pane = next.panes.find((p) => p.id === PREVIEW_ID);
  return pane && total > 0 ? pane.size / total : 0;
}
