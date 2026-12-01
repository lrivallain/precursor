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
  /** Marks an item, so the container's trailing drop leaves drags over items to them. */
  "data-drag-item": "";
}

/**
 * The container's own drop handlers: a drop anywhere in it but on an item
 * (its empty space, a button after the items) lands after its last item.
 */
export interface DragTrailingProps {
  onDragOver: (e: DragEvent) => void;
  onDragLeave: (e: DragEvent) => void;
  onDrop: (e: DragEvent) => void;
}

/** Where a drop would land in a row: before or after one of its items. */
export interface DropMark<K extends string> {
  id: K;
  side: DropSide;
}

/**
 * The row's mark, only for the drag that set it (`session`, from
 * `DragGroup.session()`): once that drag ends, or another starts, even of
 * the same item, a mark left over from it no longer shows.
 */
export function currentMark<K extends string>(
  hover: (DropMark<K> & { session: number }) | null,
  session: number | null,
): DropMark<K> | null {
  return hover && session !== null && hover.session === session ? { id: hover.id, side: hover.side } : null;
}

/** The side a drop on item `id` takes: the mark's when it is on that item, else before it. */
export function dropSideOn<K extends string>(mark: DropMark<K> | null, id: K): DropSide {
  return mark?.id === id ? mark.side : "before";
}

const onItem = (e: DragEvent): boolean => !!(e.target as Element | null)?.closest?.("[data-drag-item]");

/**
 * The item being dragged, shared by every row of one group (each pane's tab
 * bar, the edge zones): an item dragged out of one row can drop on another.
 */
export class DragGroup<K extends string> {
  private id: K | null = null;
  private serial = 0;
  private readonly emitter = new Emitter();
  readonly get = (): K | null => this.id;
  /** The drag under way, one number per drag (null between drags). */
  readonly session = (): number | null => (this.id === null ? null : this.serial);
  readonly subscribe = (callback: () => void): (() => void) => this.emitter.subscribe(callback);
  set(id: K | null): void {
    if (id === this.id) return;
    if (id !== null) this.serial += 1;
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
  const session = drag.session();
  const [hover, setHover] = useState<(DropMark<K> & { session: number }) | null>(null);
  const over = currentMark(hover, session);
  const mark = (id: K, side: DropSide) => {
    if (session !== null && (over?.id !== id || over.side !== side)) setHover({ id, side, session });
  };
  const unmark = (e: DragEvent, id: K) => {
    // Moving onto the item's own label or dot is not leaving it.
    if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
    setHover((h) => (h?.id === id ? null : h));
  };
  // The drop clears the drag too: an item moved to another row unmounts here
  // and never gets its dragend.
  const end = () => {
    drag.set(null);
    setHover(null);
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
      mark(id, before ? "before" : "after");
    },
    onDragLeave: (e) => unmark(e, id),
    onDrop: (e) => {
      e.preventDefault();
      if (dragId !== null && dragId !== id) onMove(dragId, id, dropSideOn(over, id));
      end();
    },
    onDragEnd: end,
    "data-drag-item": "",
  });
  // Anywhere in the container but on an item: the items handle the drags over them.
  const trailing = (lastId: K): DragTrailingProps => ({
    onDragOver: (e) => {
      if (onItem(e) || !accept(e)) return;
      mark(lastId, "after");
    },
    onDragLeave: (e) => unmark(e, lastId),
    onDrop: (e) => {
      if (onItem(e)) return;
      e.preventDefault();
      if (dragId !== null && dragId !== lastId) onMove(dragId, lastId, "after");
      end();
    },
  });
  const dropSide = (id: K): DropSide | null =>
    over?.id === id && dragId !== null && dragId !== id ? over.side : null;
  return { dragId, props, trailing, dropSide };
}
