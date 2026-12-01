import { useState, type DragEvent } from "react";
import type { DropSide } from "./useSectionOrder";

export type { DropSide };

export interface DragReorderProps {
  onDragStart: (e: DragEvent) => void;
  onDragOver: (e: DragEvent) => void;
  onDragLeave: (e: DragEvent) => void;
  onDrop: (e: DragEvent) => void;
  onDragEnd: () => void;
}

/**
 * Drag-reorder of a row of items (the tab bar, the sidebar's section switchers):
 * the half of the hovered item, along `axis`, picks before or after it.
 */
export function useDragReorder<K extends string>(onMove: (id: K, target: K, side: DropSide) => void, axis: "x" | "y" = "x") {
  const [dragId, setDragId] = useState<K | null>(null);
  const [over, setOver] = useState<{ id: K; side: DropSide } | null>(null);
  const end = () => {
    setDragId(null);
    setOver(null);
  };
  const props = (id: K): DragReorderProps => ({
    onDragStart: (e) => {
      setDragId(id);
      e.dataTransfer.effectAllowed = "move";
    },
    onDragOver: (e) => {
      if (dragId === null || dragId === id) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const rect = e.currentTarget.getBoundingClientRect();
      const before = axis === "x" ? e.clientX < rect.left + rect.width / 2 : e.clientY < rect.top + rect.height / 2;
      const side: DropSide = before ? "before" : "after";
      setOver((o) => (o?.id === id && o.side === side ? o : { id, side }));
    },
    // Moving onto the item's own label or dot is not leaving it.
    onDragLeave: (e) => {
      if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
      setOver((o) => (o?.id === id ? null : o));
    },
    onDrop: (e) => {
      e.preventDefault();
      if (dragId !== null && dragId !== id) onMove(dragId, id, over?.side ?? "before");
      end();
    },
    onDragEnd: end,
  });
  const dropSide = (id: K): DropSide | null =>
    over?.id === id && dragId !== null && dragId !== id ? over.side : null;
  return { dragId, props, dropSide };
}
