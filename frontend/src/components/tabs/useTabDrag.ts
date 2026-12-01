import { useState, type DragEvent } from "react";
import type { DropSide } from "../../lib/useSectionOrder";

export type { DropSide };

export interface TabDragProps {
  onDragStart: (e: DragEvent) => void;
  onDragOver: (e: DragEvent) => void;
  onDragLeave: (e: DragEvent) => void;
  onDrop: (e: DragEvent) => void;
  onDragEnd: () => void;
}

/**
 * Drag-reorder of the tab bar, with the same drop indicator as the sidebar's
 * section reorder: the half of the hovered tab picks before or after it.
 */
export function useTabDrag(onMove: (id: string, target: string, side: DropSide) => void) {
  const [dragId, setDragId] = useState<string | null>(null);
  const [over, setOver] = useState<{ id: string; side: DropSide } | null>(null);
  const end = () => {
    setDragId(null);
    setOver(null);
  };
  const props = (id: string): TabDragProps => ({
    onDragStart: (e) => {
      setDragId(id);
      e.dataTransfer.effectAllowed = "move";
    },
    onDragOver: (e) => {
      if (dragId === null || dragId === id) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const rect = e.currentTarget.getBoundingClientRect();
      const side: DropSide = e.clientX < rect.left + rect.width / 2 ? "before" : "after";
      setOver((o) => (o?.id === id && o.side === side ? o : { id, side }));
    },
    // Moving onto the tab's own title or dot is not leaving it.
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
  const dropSide = (id: string): DropSide | null =>
    over?.id === id && dragId !== null && dragId !== id ? over.side : null;
  return { dragId, props, dropSide };
}
