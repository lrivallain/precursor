import { useState, useSyncExternalStore, type CSSProperties } from "react";
import { edgeZones, tabDrag } from "../../lib/tabDrop";
import { useTabs } from "./useTabs";

type Edge = "left" | "right";

/**
 * While a tab is dragged, the left and right edges of the main area take it
 * as a new pane there (`moveToPane` to "edge-left" / "edge-right"). An edge
 * shows only where the pane it would halve is wide enough; the hovered one
 * lights up with the place the new pane takes.
 */
export function PaneDropZones({ style }: { style: CSSProperties }) {
  const tabs = useTabs();
  const dragId = useSyncExternalStore(tabDrag.subscribe, tabDrag.get);
  // Keyed by the drag, so a drag cancelled over an edge leaves nothing lit for the next.
  const [hover, setHover] = useState<{ edge: Edge; drag: string } | null>(null);
  const over = hover && hover.drag === dragId ? hover.edge : null;
  const zones = edgeZones(tabs.state(), dragId, (paneId) => tabs.canSplit(paneId));
  if (!dragId || (!zones.left && !zones.right)) return null;
  const zone = (edge: Edge) =>
    zones[edge] && (
      <div
        key={edge}
        data-pane-drop={edge}
        aria-hidden
        className={`pointer-events-auto absolute inset-y-0 w-16 ${edge === "left" ? "left-0" : "right-0"}`}
        onDragOver={(e) => {
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          if (over !== edge) setHover({ edge, drag: dragId });
        }}
        onDragLeave={() => setHover((h) => (h?.edge === edge ? null : h))}
        onDrop={(e) => {
          e.preventDefault();
          setHover(null);
          tabDrag.set(null);
          tabs.moveToPane(dragId, edge === "left" ? "edge-left" : "edge-right");
        }}
      />
    );
  return (
    <div className="pointer-events-none relative z-50 min-w-0" style={style}>
      {over && zones[over] && (
        <div
          className={`absolute inset-y-0 w-1/3 border-2 border-accent bg-accent/15 ${over === "left" ? "left-0" : "right-0"}`}
          data-pane-drop-preview={over}
        />
      )}
      {(["left", "right"] as const).map(zone)}
    </div>
  );
}
