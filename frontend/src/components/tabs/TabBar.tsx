import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { ArrowLeftToLine, ArrowRightToLine, Columns2, Pin, PinOff, Plus, RotateCcw, X, XCircle } from "lucide-react";
import { ContextMenu, type ContextMenuItem } from "../ContextMenu";
import { sectionColor } from "../../lib/sections";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";
import type { Pane } from "../../lib/panes";
import { tabUrl, type Tab } from "../../lib/tabs";
import type { TabStatus } from "../../lib/tabStatus";
import { STATUS_DOT, tabMode, tabTitle } from "./tabLabel";
import { useTabs } from "./useTabs";
import { barDropIndex, tabDrag } from "../../lib/tabDrop";
import { useDragReorder, type DragReorderProps, type DropSide } from "../../lib/useDragReorder";
import { useTabStatuses } from "./useTabStatuses";

/**
 * A pane's tabs, above its main area. With a single pane the shell shows the
 * bar above everything, and hides it with a single tab, so the app looks as
 * it does without tabs; side by side, each pane has its own. Phones get the
 * TabSheet instead.
 */
export function TabBar({ pane, split = false }: { pane: Pane; split?: boolean }) {
  const tabs = useTabs();
  const statuses = useTabStatuses();
  const [menu, setMenu] = useState<{ x: number; y: number; tab: Tab } | null>(null);
  // One drag shared by every pane's bar: a tab from another pane moves here.
  const drag = useDragReorder<string>(
    (id, target, side) => {
      const at = barDropIndex(pane.tabs, id, target, side);
      if (pane.tabs.some((t) => t.id === id)) tabs.move(id, at);
      else tabs.moveToPane(id, pane.id, at);
    },
    "x",
    tabDrag,
  );
  const list = pane.tabs;
  if (list.length < 2 && !split) return null;
  const activeId = pane.activeId;
  const focused = split && tabs.focused().id === pane.id;
  const openHome = () => {
    tabs.focusPane(pane.id);
    void tabs.openHome();
  };

  return (
    <div
      role="tablist"
      aria-label={split ? "Pane tabs" : "Tabs"}
      onKeyDown={(e) => onTablistKey(e, list.map((t) => t.id), activeId, tabs)}
      // A double click on the bar's empty space opens a tab, as in a browser.
      onDoubleClick={(e) => {
        if (e.target === e.currentTarget) openHome();
      }}
      {...drag.trailing(list[list.length - 1].id)}
      className={`hidden md:flex items-end gap-0.5 px-2 pt-1 h-9 shrink-0 border-b border-border overflow-x-auto overflow-y-hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden ${
        focused ? "bg-surface/70 shadow-[inset_0_2px_0_var(--accent)]" : "bg-surface/40"
      }`}
    >
      {list.map((tab) => (
        <TabButton
          key={tab.id}
          tab={tab}
          active={tab.id === activeId}
          status={statuses.get(tab.id) ?? null}
          onSelect={() => tabs.activate(tab.id)}
          onClose={() => tabs.close(tab.id)}
          onMenu={(e) => {
            e.preventDefault();
            setMenu({ x: e.clientX, y: e.clientY, tab });
          }}
          drag={drag.props(tab.id)}
          dragging={drag.dragId === tab.id}
          dropSide={drag.dropSide(tab.id)}
        />
      ))}
      <button
        type="button"
        className="mb-1 ml-1 shrink-0 rounded p-1 text-muted hover:bg-surface hover:text-text"
        aria-label="New tab"
        data-tooltip="New tab"
        onClick={openHome}
      >
        <Plus size={14} />
      </button>
      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          label={`${tabTitle(menu.tab)} tab`}
          items={tabMenuItems(menu.tab)}
          onClose={() => setMenu(null)}
        />
      )}
    </div>
  );
}

/** The single pane's bar, above everything; side by side, each pane draws its own. */
export function WindowTabBar() {
  const tabs = useTabs();
  return tabs.panes().length === 1 ? <TabBar pane={tabs.focused()} /> : null;
}

/** The tab context menu, shared by the bar and the phone sheet. */
export function tabMenuItems(tab: Tab): ContextMenuItem[] {
  const tabs = getTabsStore();
  return [
    tab.pinned
      ? { label: "Unpin tab", icon: PinOff, onSelect: () => tabs.setPinned(tab.id, false) }
      : { label: "Pin tab", icon: Pin, onSelect: () => tabs.setPinned(tab.id, true) },
    // Only when it can do something: a pane on the right, or room to split.
    ...(tabs.canOpenToSide(tabs.paneOf(tab.id)?.id)
      ? [
          {
            label: "Open to the side",
            icon: Columns2,
            onSelect: () => {
              tabs.focusPane(tabs.paneOf(tab.id)?.id ?? "");
              tabs.openToSide(tabUrl(tab));
            },
          },
        ]
      : []),
    ...moveItems(tab),
    { label: "Close tab", icon: X, onSelect: () => tabs.close(tab.id) },
    { label: "Close other tabs", icon: XCircle, onSelect: () => tabs.closeOthers(tab.id) },
    { label: "Reopen closed tab", icon: RotateCcw, onSelect: () => tabs.reopenClosed() },
  ];
}

/** "Move to left pane" and friends, each only when it applies (shared with ⌘K). */
export function moveItems(tab: Tab): ContextMenuItem[] {
  const tabs = getTabsStore();
  const { left, right, alone } = tabs.neighbours(tab.id);
  const paneId = tabs.paneOf(tab.id)?.id;
  return [
    ...(left ? [{ label: "Move to left pane", icon: ArrowLeftToLine, onSelect: () => tabs.moveToPane(tab.id, left.id) }] : []),
    ...(right ? [{ label: "Move to right pane", icon: ArrowRightToLine, onSelect: () => tabs.moveToPane(tab.id, right.id) }] : []),
    ...(!alone && paneId && tabs.canSplit(paneId)
      ? [{ label: "Move to new pane on the right", icon: Columns2, onSelect: () => tabs.moveToPane(tab.id, "new-right") }]
      : []),
  ];
}

const TABLIST_KEYS: Record<string, (at: number, n: number) => number> = {
  ArrowRight: (at, n) => (at + 1) % n,
  ArrowLeft: (at, n) => (at - 1 + n) % n,
  Home: () => 0,
  End: (_, n) => n - 1,
};

// The WAI-ARIA tabs pattern: roving focus with ←/→ (wrapping), Home and End,
// which also show the tab; Delete closes it.
function onTablistKey(e: KeyboardEvent, ids: string[], activeId: string, tabs: TabsStore): void {
  const move = TABLIST_KEYS[e.key];
  if ((!move && e.key !== "Delete") || (e.target as HTMLElement).getAttribute("role") !== "tab") return;
  e.preventDefault();
  if (move) tabs.activate(ids[move(ids.indexOf(activeId), ids.length)]);
  else tabs.close(activeId);
  const id = tabs.active().id;
  requestAnimationFrame(() => document.querySelector<HTMLElement>(`[role="tab"][data-tab-id="${id}"]`)?.focus());
}

interface TabButtonProps {
  tab: Tab;
  active: boolean;
  status: TabStatus;
  onSelect: () => void;
  onClose: () => void;
  onMenu: (e: MouseEvent) => void;
  drag: DragReorderProps;
  dragging: boolean;
  dropSide: DropSide | null;
}

function TabButton({ tab, active, status, onSelect, onClose, onMenu, drag, dragging, dropSide }: TabButtonProps) {
  const mode = tabMode(tab);
  const title = tabTitle(tab);
  const dot = status ? STATUS_DOT[status] : null;
  // A crowded bar scrolls: keep the tab on screen in view.
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (active) ref.current?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [active]);
  return (
    <div
      ref={ref}
      role="tab"
      aria-selected={active}
      tabIndex={active ? 0 : -1}
      draggable
      {...drag}
      onClick={onSelect}
      onAuxClick={(e) => {
        if (e.button === 1) onClose();
      }}
      onContextMenu={onMenu}
      data-tab-id={tab.id}
      onKeyDown={(e) => {
        // Keys on the nested Close button are its own.
        if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
        e.preventDefault();
        onSelect();
      }}
      data-tooltip={dot ? `${title}\n${dot.label}` : title}
      className={`group relative flex items-center gap-1.5 h-8 min-w-0 max-w-[13rem] shrink-0 rounded-t-md border border-b-0 px-2 text-xs cursor-pointer select-none ${
        active ? "bg-bg border-border text-text" : "border-transparent text-muted hover:bg-surface hover:text-text"
      } ${dragging ? "opacity-40" : ""}`}
    >
      {/* Where the dragged tab lands, as in the sidebar's section reorder. */}
      {dropSide && (
        <span
          aria-hidden
          className={`pointer-events-none absolute inset-y-1 w-0.5 rounded-full bg-accent ${dropSide === "before" ? "-left-0.5" : "-right-0.5"}`}
        />
      )}
      {tab.pinned && <Pin size={11} className="shrink-0" aria-hidden />}
      <span aria-hidden className={`shrink-0 ${mode ? sectionColor(mode).accentText : "text-muted"}`}>
        <span className="block h-2 w-2 rounded-sm bg-current" />
      </span>
      <span className="truncate">{title}</span>
      {dot && <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot.className}`} aria-label={dot.label} />}
      {!tab.pinned && (
        <button
          type="button"
          aria-label={`Close ${title}`}
          data-tooltip="Close tab"
          className={`shrink-0 rounded p-0.5 hover:bg-border/60 ${active ? "" : "opacity-0 group-hover:opacity-100"}`}
          onClick={(e) => {
            e.stopPropagation();
            onClose();
          }}
        >
          <X size={12} />
        </button>
      )}
    </div>
  );
}
