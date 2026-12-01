import { useEffect, useRef, type RefObject } from "react";
import { allTabs, dragSizes, type Pane } from "../../lib/panes";
import { useMouseDrag } from "../../lib/resizeCore";
import { ActiveTabContext, TabIdContext, VisibleTabContext } from "../../lib/tabContext";
import { getTabsStore } from "../../lib/tabsStore";
import { useIsNarrow } from "../../lib/useMediaQuery";
import { RouteSourceProvider } from "../../lib/useRoute";
import { ResizeHandle } from "../ResizeHandle";
import { TabWorkspace } from "../shell/TabWorkspace";
import { PaneDropZones } from "./PaneDropZones";
import { TabBar } from "./TabBar";
import { useTabs } from "./useTabs";

/**
 * The panes, left to right, as the columns of one grid: each pane's tab bar
 * on top (with a single pane, the shell draws the bar across the window
 * instead), then the workspace of its tab on screen, with that tab's own
 * sidebar and main area, on its own route source.
 *
 * The workspaces of every mounted tab, whatever their pane, are one keyed
 * list in a stable order, each placed in its pane's column: a tab moved to
 * another pane keeps its React parent and DOM position, so it never remounts
 * (draft, scroll, editors). A tab that is not on screen stays fully mounted,
 * effects included: it is only hidden (`display: none`) and `inert`. Its
 * window key and pointer handlers check `useIsActiveTab()` (the focused
 * pane's tab), its polling `useIsVisibleTab()`. Discarded tabs are not
 * rendered; they remount on activation. Phones show the focused pane only.
 */
export function TabHost() {
  const tabs = useTabs();
  const narrow = useIsNarrow();
  const rowRef = useRef<HTMLDivElement>(null);
  usePaneCap(rowRef);
  const focused = tabs.focused();
  const shown = narrow ? [focused] : tabs.panes();
  const split = shown.length > 1;
  const column = new Map(shown.map((pane, i) => [pane.id, i + 1]));
  const row = split ? 2 : 1;
  // Sorted by id (creation order), never by pane, so a move doesn't reorder the DOM.
  const mounted = allTabs(tabs.state())
    .filter((t) => tabs.isMounted(t.id))
    .sort((a, b) => (a.id < b.id ? -1 : 1));
  return (
    <div
      ref={rowRef}
      className="grid min-h-0 min-w-0 flex-1"
      style={{
        gridTemplateColumns: shown.map((p) => `minmax(0, ${split ? p.size : 1}fr)`).join(" "),
        gridTemplateRows: split ? "auto minmax(0, 1fr)" : "minmax(0, 1fr)",
      }}
    >
      {split &&
        shown.map((pane, i) => (
          <div
            key={pane.id}
            data-pane-bar={pane.id}
            className="min-w-0"
            style={{ gridColumn: i + 1, gridRow: 1 }}
            onPointerDownCapture={() => tabs.focusPane(pane.id)}
          >
            <TabBar pane={pane} split />
          </div>
        ))}
      {mounted.map((tab) => {
        const pane = tabs.paneOf(tab.id)!;
        const col = column.get(pane.id);
        const visible = col != null && tab.id === pane.activeId;
        return (
          <div
            key={tab.id}
            data-tab-id={tab.id}
            data-pane-of={pane.id}
            className={visible ? "flex min-h-0 min-w-0" : "hidden"}
            style={visible ? { gridColumn: col, gridRow: row } : undefined}
            inert={!visible}
            // A click in a pane, or tabbing into it, focuses it; the click still lands.
            onPointerDownCapture={() => tabs.focusPane(pane.id)}
            onFocusCapture={(e) => {
              if ((e.target as HTMLElement).matches?.(":focus-visible")) tabs.focusPane(pane.id);
            }}
          >
            <TabIdContext.Provider value={tab.id}>
              <VisibleTabContext.Provider value={visible}>
                <ActiveTabContext.Provider value={visible && pane.id === focused.id}>
                  <RouteSourceProvider source={tabs.source(tab.id)}>
                    <TabWorkspace tabId={tab.id} />
                  </RouteSourceProvider>
                </ActiveTabContext.Provider>
              </VisibleTabContext.Provider>
            </TabIdContext.Provider>
          </div>
        );
      })}
      {!narrow && <PaneDropZones style={{ gridColumn: "1 / -1", gridRow: row }} />}
      {/* Drawn over the workspaces (pointer events pass through): the line
          between panes and its resize handle, the full height. */}
      {split &&
        shown.map((pane, i) => (
          <PaneFrame key={pane.id} pane={pane} index={i} last={i === shown.length - 1} focused={pane.id === focused.id} rowRef={rowRef} />
        ))}
    </div>
  );
}

// The row's width, for the split rules (a pane halves only into two of the minimum width).
function usePaneCap(rowRef: RefObject<HTMLDivElement | null>): void {
  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => getTabsStore().setRowWidth(row.clientWidth));
    observer.observe(row);
    return () => observer.disconnect();
  }, [rowRef]);
}

interface PaneFrameProps {
  pane: Pane;
  index: number;
  last: boolean;
  focused: boolean;
  rowRef: RefObject<HTMLDivElement | null>;
}

function PaneFrame({ pane, index, last, focused, rowRef }: PaneFrameProps) {
  const tabs = getTabsStore();
  const startRef = useRef<{ sizes: number[]; width: number } | null>(null);
  const onResize = useMouseDrag({
    cursor: "col-resize",
    onStart: () => {
      startRef.current = { sizes: tabs.panes().map((p) => p.size), width: rowRef.current?.clientWidth ?? 0 };
    },
    onMove: (dx) => {
      const start = startRef.current;
      if (start) tabs.resize(dragSizes(start.sizes, index, dx, start.width));
    },
  });
  return (
    <div
      data-pane-id={pane.id}
      data-focused-pane={focused ? "" : undefined}
      className={`pointer-events-none relative min-w-0 ${last ? "" : "border-r border-border"}`}
      style={{ gridColumn: index + 1, gridRow: "1 / -1" }}
    >
      {!last && (
        <div className="pointer-events-auto">
          <ResizeHandle onMouseDown={onResize} />
        </div>
      )}
    </div>
  );
}
