import { useEffect, useRef, type RefObject } from "react";
import { maxPanes, dragSizes, type Pane } from "../../lib/panes";
import { useMouseDrag } from "../../lib/resizeCore";
import { ActiveTabContext, TabIdContext, VisibleTabContext } from "../../lib/tabContext";
import { getTabsStore } from "../../lib/tabsStore";
import { useIsNarrow } from "../../lib/useMediaQuery";
import { RouteSourceProvider } from "../../lib/useRoute";
import { ResizeHandle } from "../ResizeHandle";
import { TabWorkspace } from "../shell/TabWorkspace";
import { TabBar } from "./TabBar";
import { useTabs } from "./useTabs";

/**
 * The panes, left to right. Each is a column: its tab bar on top (with a
 * single pane, the shell draws the bar across the window instead), then the
 * workspaces of its mounted tabs, each with its own sidebar and main area, on
 * their own route sources. A tab that is not on screen stays fully mounted,
 * effects included, so nothing is torn down or reset on a switch: it is only
 * hidden (`display: none`) and `inert`. Its window key and pointer handlers
 * check `useIsActiveTab()` (the focused pane's tab), its polling
 * `useIsVisibleTab()`. Discarded tabs are not rendered; they remount on
 * activation. Phones show the focused pane only.
 */
export function TabHost() {
  const tabs = useTabs();
  const narrow = useIsNarrow();
  const rowRef = useRef<HTMLDivElement>(null);
  usePaneCap(rowRef);
  const panes = tabs.panes();
  const split = panes.length > 1 && !narrow;
  const focusedId = tabs.focused().id;
  return (
    <div ref={rowRef} className="flex min-w-0 flex-1">
      {panes.map((pane, i) => (
        <PaneView
          key={pane.id}
          pane={pane}
          index={i}
          split={split}
          focused={pane.id === focusedId}
          shown={!narrow || pane.id === focusedId}
          last={i === panes.length - 1}
          rowRef={rowRef}
        />
      ))}
    </div>
  );
}

// How many panes fit in the row, for "Open to the side".
function usePaneCap(rowRef: RefObject<HTMLDivElement | null>): void {
  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => getTabsStore().setPaneCap(maxPanes(row.clientWidth)));
    observer.observe(row);
    return () => observer.disconnect();
  }, [rowRef]);
}

interface PaneViewProps {
  pane: Pane;
  index: number;
  split: boolean;
  focused: boolean;
  /** False for the other panes on phones, which show the focused one only. */
  shown: boolean;
  last: boolean;
  rowRef: RefObject<HTMLDivElement | null>;
}

function PaneView({ pane, index, split, focused, shown, last, rowRef }: PaneViewProps) {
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
    <section
      aria-label={split ? `Pane ${index + 1}` : undefined}
      data-pane-id={pane.id}
      data-focused-pane={split && focused ? "" : undefined}
      className={shown ? `relative flex min-w-0 flex-col ${split && !last ? "border-r border-border" : ""}` : "hidden"}
      inert={!shown}
      style={{ flexGrow: pane.size, flexBasis: 0 }}
      // A click in a pane, or tabbing into it, focuses it; the click still lands.
      onPointerDownCapture={() => tabs.focusPane(pane.id)}
      onFocusCapture={(e) => {
        if ((e.target as HTMLElement).matches?.(":focus-visible")) tabs.focusPane(pane.id);
      }}
    >
      {split && <TabBar pane={pane} split />}
      <div className="flex min-h-0 min-w-0 flex-1">
        {pane.tabs.map((tab) => {
          if (!tabs.isMounted(tab.id)) return null;
          const visible = shown && tab.id === pane.activeId;
          return (
            <div key={tab.id} className={visible ? "contents" : "hidden"} inert={!visible} data-tab-id={tab.id}>
              <TabIdContext.Provider value={tab.id}>
                <VisibleTabContext.Provider value={visible}>
                  <ActiveTabContext.Provider value={visible && focused}>
                    <RouteSourceProvider source={tabs.source(tab.id)}>
                      <TabWorkspace tabId={tab.id} />
                    </RouteSourceProvider>
                  </ActiveTabContext.Provider>
                </VisibleTabContext.Provider>
              </TabIdContext.Provider>
            </div>
          );
        })}
      </div>
      {split && !last && <ResizeHandle onMouseDown={onResize} />}
    </section>
  );
}
