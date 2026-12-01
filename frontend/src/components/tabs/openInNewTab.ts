import { Columns2, SquareArrowOutUpRight } from "lucide-react";
import { getTabsStore } from "../../lib/tabsStore";
import type { ContextMenuItem } from "../ContextMenu";

/** ⌘-click, Ctrl-click or a middle click: open in a background tab. */
export function wantsNewTab(e: { metaKey: boolean; ctrlKey: boolean; button: number }): boolean {
  return e.button === 1 || (e.button === 0 && (e.metaKey || e.ctrlKey));
}

/** ⌥/Alt-click alone: open to the side. */
export function wantsToSide(e: { metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; altKey: boolean; button: number }): boolean {
  return e.button === 0 && e.altKey && !e.metaKey && !e.ctrlKey && !e.shiftKey;
}

/** Open an in-app URL in the pane beside the focused one (a new pane if there is none). */
export function openToSide(url: string): void {
  getTabsStore().openToSide(url);
}

/** Open an in-app URL in a new tab behind the current one (or leave the tab already showing it). */
export function openInBackgroundTab(url: string): void {
  getTabsStore().open(url, { background: true });
}

interface ClickLike {
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  button: number;
  preventDefault: () => void;
  stopPropagation: () => void;
}

/**
 * The open-in-new-tab gesture on an item that isn't a link (a sidebar row):
 * ⌘/Ctrl-click or a middle click opens `url` in a background tab, ⌥/Alt-click
 * opens it to the side. Call it
 * from both `onClick` and `onAuxClick`; true when it handled the click, so
 * `onClick` skips its own selection.
 */
export function openOnNewTabGesture(e: ClickLike, url: string | null): boolean {
  if (!url) return false;
  // No room to the side: an ⌥-click is a plain click.
  const side = wantsToSide(e) && getTabsStore().canOpenToSide();
  if (wantsToSide(e) && !side) return false;
  if (!side && (!wantsNewTab(e) || e.shiftKey || e.altKey)) return false;
  e.preventDefault();
  e.stopPropagation();
  if (side) openToSide(url);
  else openInBackgroundTab(url);
  return true;
}

/** Click handlers for a row that opens `url` (null: no gesture) and otherwise runs `onSelect`. */
export function newTabClickProps(url: string | null, onSelect: () => void) {
  return {
    onClick: (e: ClickLike) => {
      if (!openOnNewTabGesture(e, url)) onSelect();
    },
    onAuxClick: (e: ClickLike) => void openOnNewTabGesture(e, url),
    // A middle press would otherwise start the browser's autoscroll.
    onMouseDown: (e: { button: number; preventDefault: () => void }) => {
      if (e.button === 1 && url) e.preventDefault();
    },
  };
}

/** The "Open in new tab" and (when it can do something) "Open to the side" rows of an item's context menu. */
export function openInTabItems(url: string): ContextMenuItem[] {
  return [
    { label: "Open in new tab", icon: SquareArrowOutUpRight, onSelect: () => openInBackgroundTab(url) },
    ...(getTabsStore().canOpenToSide() ? [{ label: "Open to the side", icon: Columns2, onSelect: () => openToSide(url) }] : []),
  ];
}
