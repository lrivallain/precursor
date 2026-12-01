import type { ReactNode } from "react";
import { Home, Plus, Search } from "lucide-react";
import { Z_INDEX } from "../../lib/constants";
import type { SectionPlugin } from "../../lib/plugins";
import { sectionColor } from "../../lib/sections";
import { useDragReorder, type DropSide } from "../../lib/useDragReorder";
import type { SectionNavProps, SidebarMode } from "../Sidebar";
import { EMPTY_SECTIONS, newActionLabel, supportsNew, useOrderedModes, type ModeDef } from "./sectionModes";

// Small dot overlay for the collapsed sidebar's mode icons — signals "this mode
// has unread items" without room for a count.
function ModeUnreadDot({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <span
      className="absolute right-1 top-1 h-2 w-2 rounded-full bg-blue-500 ring-2 ring-bg"
      aria-label={`${count} unread`}
    />
  );
}

// Hover label rendered as a flush continuation of the icon: same section
// tint, no gap/border, squared seam — so it reads as the icon extending into
// a pill rather than a detached bubble. An opaque base (bg-bg) under the tint
// keeps content from bleeding through, matching the button's own tint-over-bg.
function Flyout({ show, label, tint }: { show: boolean; label: string; tint: string }) {
  if (!show) return null;
  return (
    <span
      className={`pointer-events-none absolute inset-y-0 left-full flex items-center rounded-r-md bg-bg opacity-0 transition-opacity group-hover:opacity-100 ${Z_INDEX.POPOVER}`}
    >
      <span className={`flex h-full items-center whitespace-nowrap rounded-r-md pl-2 pr-3 text-sm font-medium ${tint}`}>
        {label}
      </span>
    </span>
  );
}

interface RailButtonsProps {
  mode: SidebarMode;
  atHome?: boolean;
  onGoHome?: () => void;
  onOpenPalette?: () => void;
  onModeChange: (mode: SidebarMode) => void;
  onNew: () => void;
  unreadByMode?: Partial<Record<SidebarMode, number>>;
  liveEnabled?: boolean;
  orderedModes: ModeDef[];
  onReorder: (dragged: SidebarMode, target: SidebarMode, side: DropSide) => void;
  showNew?: boolean;
  labelOnHover?: boolean;
  /** The plugin section currently open, when one is. */
  activeSection?: SectionPlugin | null;
}

// Vertical section rail contents: Home, the ⌘K search launcher, a separator,
// then every enabled section (and — in the collapsed sidebar — the "New"
// action). Shared by the collapsed sidebar, the expanded "rail" navigation
// style, and the home rail so they stay in lockstep. Home is rendered whenever
// `onGoHome` is passed and Search whenever `onOpenPalette` is passed; both sit
// in the same leading group above the separator. `showNew` controls the
// trailing "New" button (kept in the collapsed rail, which has no header; the
// expanded rail relies on the header "+"). `labelOnHover` reveals the full
// section name as a flyout pill next to each icon (expanded rail) instead of
// the collapsed rail's hover tooltip. Section buttons are draggable: dropping
// one before another persists a new section order via `onReorder`.
function SectionRailButtons({
  mode,
  atHome = false,
  onGoHome,
  onOpenPalette,
  onModeChange,
  onNew,
  unreadByMode,
  liveEnabled = true,
  orderedModes,
  onReorder,
  showNew = true,
  labelOnHover = false,
  activeSection = null,
}: RailButtonsProps) {
  // Plugin sections arrive pre-filtered (only installed *and* enabled ones are
  // passed in), so Live is the only conditional core section left.
  const modes = orderedModes.filter((m) => m.mode !== "live" || liveEnabled);
  const drag = useDragReorder<SidebarMode>(onReorder, "y");
  const tooltip = (label: string) => (labelOnHover ? undefined : label);
  const newLabel = newActionLabel(mode, activeSection);
  return (
    <>
      {onGoHome && (
        <button
          className={`group relative p-2 rounded ${atHome ? "bg-accent/15 text-accent" : "hover:bg-surface"}`}
          aria-label="Home"
          data-tooltip={tooltip("Home")}
          onClick={onGoHome}
        >
          <Home size={18} />
          <Flyout show={labelOnHover} label="Home" tint="bg-surface text-text" />
        </button>
      )}
      {onOpenPalette && (
        <button
          className="group relative p-2 rounded hover:bg-surface"
          aria-label="Jump to section"
          data-tooltip={tooltip("Search or jump to section (⌘K or /)")}
          onClick={onOpenPalette}
        >
          <Search size={18} />
          <Flyout show={labelOnHover} label="Jump to section" tint="bg-surface text-text" />
        </button>
      )}
      {(onGoHome || onOpenPalette) && <div className="my-1 h-px w-6 bg-border" />}
      {modes.map((m) => {
        const isActive = !atHome && mode === m.mode;
        const dropSide = drag.dropSide(m.mode);
        return (
          <button
            key={m.mode}
            draggable
            className={`group relative p-2 rounded ${labelOnHover ? "hover:rounded-r-none" : ""} ${isActive ? sectionColor(m.mode).activeTab : sectionColor(m.mode).hoverTab} ${drag.dragId === m.mode ? "opacity-40" : ""}`}
            aria-label={m.label}
            data-tooltip={tooltip(m.label)}
            onClick={() => onModeChange(m.mode)}
            {...drag.props(m.mode)}
          >
            {dropSide && (
              <span
                className={`pointer-events-none absolute inset-x-1 h-0.5 rounded-full bg-accent ${dropSide === "before" ? "-top-1" : "-bottom-1"}`}
              />
            )}
            <m.Icon size={18} />
            <ModeUnreadDot count={unreadByMode?.[m.mode] ?? 0} />
            <Flyout show={labelOnHover} label={m.label} tint={sectionColor(m.mode).icon} />
          </button>
        );
      })}
      {showNew && supportsNew(mode, activeSection) && (
        <>
          <div className="my-1 h-px w-6 bg-border" />
          <button
            className="group relative p-2 rounded hover:bg-surface"
            aria-label={newLabel}
            data-tooltip={tooltip(newLabel)}
            onClick={onNew}
          >
            <Plus size={18} />
            <Flyout show={labelOnHover} label={newLabel} tint="bg-surface text-text" />
          </button>
        </>
      )}
    </>
  );
}

// Standalone vertical navigation rail — the bordered column that hosts
// `SectionRailButtons`. Rendered by the expanded sidebar's "rail" style and,
// independently, on the home launcher so the vertical navigation stays visible
// there too (the horizontal "tabs" style has no such standalone form). Owns the
// shared section order so a drag-reorder here syncs with the sidebar live.
export function SectionRail({
  mode,
  atHome = false,
  onGoHome,
  onOpenPalette,
  onModeChange,
  onNew,
  unreadByMode,
  liveEnabled = true,
  pluginSections = EMPTY_SECTIONS,
  footer,
}: SectionNavProps & { footer?: ReactNode }) {
  const { orderedModes, reorder } = useOrderedModes(pluginSections);
  return (
    <nav aria-label="Sections" className="flex w-12 shrink-0 flex-col items-center gap-1 border-r border-border py-2">
      <SectionRailButtons
        mode={mode}
        atHome={atHome}
        onGoHome={onGoHome}
        onOpenPalette={onOpenPalette}
        onModeChange={onModeChange}
        onNew={onNew}
        unreadByMode={unreadByMode}
        liveEnabled={liveEnabled}
        orderedModes={orderedModes}
        onReorder={reorder}
        showNew={false}
        labelOnHover
      />
      <div className="flex-1" />
      {footer}
    </nav>
  );
}
