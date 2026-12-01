import { useState, useSyncExternalStore, type DragEvent } from "react";
import { Emitter } from "./externalStore";
import type { DropSide } from "./useSectionOrder";

export type { DropSide };

export interface DragReorderProps {
  onDragStart: (e: DragEvent) => void;
  onDragOver: (e: DragEvent) => void;
  onDragLeave: (e: DragEvent) => void;
  onDrop: (e: DragEvent) => void;
  onDragEnd: () => void;
}

/** The container's own drop handlers: a drop on its empty space lands after its last item. */
export interface DragTrailingProps {
  onDragOver: (e: DragEvent) => void;
  onDrop: (e: DragEvent) => void;
}

/**
 * The item being dragged, shared by every row of one group (each pane's tab
 * bar, the edge zones): an item dragged out of one row can drop on another.
 */
export class DragGroup<K extends string> {
  private id: K | null = null;
  private readonly emitter = new Emitter();
  readonly get = (): K | null => this.id;
  readonly subscribe = (callback: () => void): (() => void) => this.emitter.subscribe(callback);
  set(id: K | null): void {
    if (id === this.id) return;
    this.id = id;
    this.emitter.emit();
  }
}

/**
 * Drag-reorder of a row of items (the tab bar, the sidebar's section switchers):
 * the half of the hovered item, along `axis`, picks before or after it. Rows
 * sharing a `group` also take items dragged from each other: `onMove` then
 * gets an id that is not one of this row's.
 */
export function useDragReorder<K extends string>(
  onMove: (id: K, target: K, side: DropSide) => void,
  axis: "x" | "y" = "x",
  group?: DragGroup<K>,
) {
  const [own] = useState(() => new DragGroup<K>());
  const drag = group ?? own;
  const dragId = useSyncExternalStore(drag.subscribe, drag.get);
  const [over, setOver] = useState<{ id: K; side: DropSide } | null>(null);
  // The drop clears the drag too: an item moved to another row unmounts here
  // and never gets its dragend.
  const end = () => {
    drag.set(null);
    setOver(null);
  };
  const accept = (e: DragEvent): boolean => {
    if (dragId === null) return false;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    return true;
  };
  const props = (id: K): DragReorderProps => ({
    onDragStart: (e) => {
      drag.set(id);
      e.dataTransfer.effectAllowed = "move";
    },
    onDragOver: (e) => {
      if (dragId === id || !accept(e)) return;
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
  // Only the container's own empty space: the items handle the drags over them.
  const trailing = (lastId: K): DragTrailingProps => ({
    onDragOver: (e) => {
      if (e.target !== e.currentTarget || !accept(e)) return;
      setOver((o) => (o?.id === lastId && o.side === "after" ? o : { id: lastId, side: "after" }));
    },
    onDrop: (e) => {
      if (e.target !== e.currentTarget) return;
      e.preventDefault();
      if (dragId !== null && dragId !== lastId) onMove(dragId, lastId, "after");
      end();
    },
  });
  const dropSide = (id: K): DropSide | null =>
    over?.id === id && dragId !== null && dragId !== id ? over.side : null;
  return { dragId, props, trailing, dropSide };
}
