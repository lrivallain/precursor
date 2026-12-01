import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { sectionColor } from "../../lib/sections";
import { useDragReorder, type DropSide } from "../../lib/useDragReorder";
import type { SidebarMode } from "../Sidebar";
import { UnreadBadge } from "./TopicRows";
import type { ModeDef } from "./sectionModes";

// The scrollable row's arrows, the active tab kept in view, and the wheel
// mapped to horizontal scroll.
function useScrollRow(mode: SidebarMode, count: number) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const activeRef = useRef<HTMLButtonElement>(null);
  const [canLeft, setCanLeft] = useState(false);
  const [canRight, setCanRight] = useState(false);

  // Recompute which arrows are actionable based on the current scroll offset.
  const updateArrows = useCallback((): void => {
    const el = scrollRef.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    setCanLeft(el.scrollLeft > 1);
    setCanRight(el.scrollLeft < max - 1);
  }, []);

  // Scroll the active tab fully into view (with a small margin) whenever it is
  // clipped by either edge. Uses viewport rects so it's correct regardless of
  // the surrounding arrow buttons, and keeps a gap so the tab never tucks under
  // an arrow.
  const scrollActiveIntoView = useCallback((): void => {
    const el = scrollRef.current;
    const btn = activeRef.current;
    if (!el || !btn) return;
    const PAD = 8;
    const cRect = el.getBoundingClientRect();
    const bRect = btn.getBoundingClientRect();
    let delta = 0;
    if (bRect.left < cRect.left + PAD) {
      delta = bRect.left - (cRect.left + PAD);
    } else if (bRect.right > cRect.right - PAD) {
      delta = bRect.right - (cRect.right - PAD);
    }
    if (delta !== 0) el.scrollBy({ left: delta, behavior: "smooth" });
  }, []);

  // Recenter the active tab on genuine layout changes (window / sidebar
  // resize), observing the OUTER wrapper rather than the inner scroll row.
  // The arrow buttons are flex siblings of the scroll row, so their appearing
  // or disappearing mid-scroll would resize the row and — if observed — snap
  // the view back to the active tab, making other tabs unreachable via the
  // arrows. The wrapper's width is unaffected by that arrow toggle, so it only
  // fires on real resizes.
  useLayoutEffect(() => {
    const wrapper = wrapperRef.current;
    if (!wrapper) return;
    updateArrows();
    const ro = new ResizeObserver(() => {
      updateArrows();
      scrollActiveIntoView();
    });
    ro.observe(wrapper);
    return () => ro.disconnect();
  }, [updateArrows, scrollActiveIntoView, count]);

  // Keep the selected mode fully visible when it *changes*. Deliberately does
  // not depend on canLeft/canRight: those toggle on every manual scroll (via
  // onScroll -> updateArrows), and re-running scrollActiveIntoView here would
  // snap the row back to the active tab, making other tabs unreachable.
  useEffect(() => {
    scrollActiveIntoView();
    updateArrows();
  }, [mode, count, scrollActiveIntoView, updateArrows]);

  const scrollBy = useCallback((dir: 1 | -1): void => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollBy({ left: dir * Math.max(el.clientWidth * 0.6, 96), behavior: "smooth" });
  }, []);

  // Let a vertical mouse wheel scroll the horizontal row: a plain wheel has no
  // deltaX, so without this the row is only reachable via the arrows or a
  // trackpad. Registered natively with { passive: false } because React's
  // synthetic onWheel is passive and can't preventDefault. Only hijacks the
  // wheel when the row actually overflows and the gesture is vertical-dominant,
  // so trackpad horizontal swipes and non-overflowing rows behave normally.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent): void => {
      if (el.scrollWidth <= el.clientWidth) return;
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      el.scrollLeft += e.deltaY;
      e.preventDefault();
      updateArrows();
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [updateArrows]);

  return { wrapperRef, scrollRef, activeRef, canLeft, canRight, updateArrows, scrollBy };
}

interface Props {
  mode: SidebarMode;
  onModeChange: (mode: SidebarMode) => void;
  atHome?: boolean;
  unreadByMode?: Partial<Record<SidebarMode, number>>;
  liveEnabled?: boolean;
  onOpenPalette?: () => void;
  orderedModes: ModeDef[];
  onReorder: (dragged: SidebarMode, target: SidebarMode, side: DropSide) => void;
}

// Horizontal mode switcher: all modes live in a single scrollable row so the
// active mode is never hidden behind an overflow menu. Left/right chevrons
// appear only when the row overflows, and the active tab is auto-scrolled into
// view whenever it changes, keeping the current activity visible.
export function ModeSwitcher({
  mode,
  onModeChange,
  atHome = false,
  unreadByMode,
  liveEnabled = true,
  onOpenPalette,
  orderedModes,
  onReorder,
}: Props) {
  const modes = useMemo(
    () => orderedModes.filter((m) => m.mode !== "live" || liveEnabled),
    [orderedModes, liveEnabled],
  );
  const drag = useDragReorder<SidebarMode>(onReorder, "x");
  const { wrapperRef, scrollRef, activeRef, canLeft, canRight, updateArrows, scrollBy } = useScrollRow(mode, modes.length);

  return (
    <div
      ref={wrapperRef}
      className="relative flex items-stretch gap-1 px-2 py-2 border-b border-border"
    >
      {onOpenPalette && (
        <button
          type="button"
          className="flex shrink-0 items-center justify-center rounded px-1.5 text-muted hover:bg-surface hover:text-text"
          aria-label="Jump to section"
          data-tooltip="Search or jump to section (⌘K or /)"
          onClick={onOpenPalette}
        >
          <Search size={16} />
        </button>
      )}
      {canLeft && (
        <button
          type="button"
          className="flex shrink-0 items-center justify-center rounded px-1 text-muted hover:bg-surface hover:text-text"
          aria-label="Scroll modes left"
          data-tooltip="Scroll left"
          onClick={() => scrollBy(-1)}
        >
          <ChevronLeft size={16} />
        </button>
      )}
      <div
        ref={scrollRef}
        className="no-scrollbar flex flex-1 gap-1 overflow-x-auto scroll-smooth"
        onScroll={updateArrows}
      >
        {modes.map((m) => {
          const unread = unreadByMode?.[m.mode] ?? 0;
          const isActive = !atHome && mode === m.mode;
          const dropSide = drag.dropSide(m.mode);
          return (
            <button
              key={m.mode}
              ref={isActive ? activeRef : undefined}
              draggable
              className={`relative flex shrink-0 items-center justify-center gap-1.5 rounded px-3 py-1.5 text-sm ${
                isActive
                  ? sectionColor(m.mode).activeTab
                  : `text-muted ${sectionColor(m.mode).hoverTab}`
              } ${drag.dragId === m.mode ? "opacity-40" : ""}`}
              onClick={() => onModeChange(m.mode)}
              {...drag.props(m.mode)}
            >
              {dropSide && (
                <span
                  className={`pointer-events-none absolute inset-y-1 w-0.5 rounded-full bg-accent ${dropSide === "before" ? "-left-0.5" : "-right-0.5"}`}
                />
              )}
              <m.Icon size={14} /> <span className="whitespace-nowrap">{m.label}</span>
              {unread > 0 && !isActive && <UnreadBadge count={unread} />}
            </button>
          );
        })}
      </div>
      {canRight && (
        <button
          type="button"
          className="flex shrink-0 items-center justify-center rounded px-1 text-muted hover:bg-surface hover:text-text"
          aria-label="Scroll modes right"
          data-tooltip="Scroll right"
          onClick={() => scrollBy(1)}
        >
          <ChevronRight size={16} />
        </button>
      )}
    </div>
  );
}
