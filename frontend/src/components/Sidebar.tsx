import type { ReactNode } from "react";
import { AlarmClock, PanelLeftOpen, Plus } from "lucide-react";
import type { SectionPlugin } from "../lib/plugins";
import type { RemindersController } from "../lib/useRemindersController";
import type { TopicsController } from "../lib/useTopicsController";
import { useResizableWidth } from "../lib/useResizableWidth";
import { useSidebarNavStyle } from "../lib/useSidebarNavStyle";
import { SectionHeader, useCollapsedSections } from "./CollapsibleSection";
import { PersonaMenu } from "./PersonaMenu";
import { ResizeHandle } from "./ResizeHandle";
import { ModeSwitcher } from "./sidebar/ModeSwitcher";
import { ReminderRow } from "./sidebar/ReminderRow";
import { SectionRail } from "./sidebar/SectionRail";
import { SidebarHeader } from "./sidebar/SidebarHeader";
import { CORE_MODE_KEYS, EMPTY_SECTIONS, newActionLabel, supportsNew, useOrderedModes } from "./sidebar/sectionModes";
import { TopicTreePane } from "./sidebar/TopicTreePane";

export { SectionRail };

/** The sections core itself ships. */
export type CoreSidebarMode =
  | "topics"
  | "chats"
  | "live"
  | "workspaces"
  | "agents"
  | "workflows"
  | "steps"
  | "iq";

/**
 * A section key: one of core's own, or the id of a section contributed by a
 * plugin. The `string & {}` arm keeps editor completion for the core names
 * while still accepting an arbitrary plugin id.
 */
export type SidebarMode = CoreSidebarMode | (string & {});


/**
 * The section navigation shared by the sidebar and the standalone home rail:
 * the current mode, how to change it, and what the switchers badge.
 */
export interface SectionNavProps {
  mode: SidebarMode;
  /** Whether the root home launcher is active (no mode selected). */
  atHome?: boolean;
  /** Navigate to the root home launcher. */
  onGoHome?: () => void;
  /** Opens the command palette (⌘K) for width-independent section jumps. */
  onOpenPalette?: () => void;
  onModeChange: (mode: SidebarMode) => void;
  /** Mode-aware "New" action (topic / chat / workspace) in the header. */
  onNew: () => void;
  /** Per-mode unread totals, used to badge the mode switcher tabs. */
  unreadByMode?: Partial<Record<SidebarMode, number>>;
  /** Whether the Live section is enabled (hides its tab when off). */
  liveEnabled?: boolean;
  /** Plugin-contributed sections that are installed *and* currently enabled. */
  pluginSections?: SectionPlugin[];
}

/** Each section's own list, rendered in the body in place of the topic tree. */
export interface SidebarSlots {
  /** Rendered when mode === "chats" (the chat list). */
  chats?: ReactNode;
  /** Rendered when mode === "live" (the meeting session list). */
  live?: ReactNode;
  /** Rendered when mode === "workspaces" (the workspace list). */
  workspaces?: ReactNode;
  agents?: ReactNode;
  workflows?: ReactNode;
  steps?: ReactNode;
  iq?: ReactNode;
  /** Rendered when a plugin section is active (its own list). */
  plugin?: ReactNode;
}

interface Props {
  nav: SectionNavProps;
  /** The topic tree, its collections and its row actions. */
  topics: TopicsController;
  streamingTopicIds: number[];
  /** Fired reminders, shown in a dedicated section across topics & chats, plus
      the tree's reminder flags and its "Set reminder" action. */
  reminders: RemindersController;
  slots: SidebarSlots;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onOpenGlobalSettings: () => void;
  onOpenArchive: () => void;
  onManageCollections: () => void;
  /** Rendered as an off-canvas drawer on phone-sized viewports: the sidebar
      takes a share of the screen instead of the persisted pixel width, and
      trades the resize/collapse affordances for a dismiss button. */
  narrow?: boolean;
  /** Dismiss the drawer. Only used when `narrow`. */
  onClose?: () => void;
}


interface RailFooterProps {
  collapsed: boolean;
  /** The "New …" action's label, null when the section has none. */
  newLabel: string | null;
  onNew: () => void;
  onToggleCollapsed: () => void;
  onOpenSettings: () => void;
  onOpenArchive: () => void;
}

// The bottom of the rail: in the collapsed sidebar, "New" and "Expand", then the persona menu.
function RailFooter({ collapsed, newLabel, onNew, onToggleCollapsed, onOpenSettings, onOpenArchive }: RailFooterProps) {
  return (
    <>
      {collapsed && (
        <>
          {newLabel && (
            <button
              type="button"
              className="rounded p-2 hover:bg-surface"
              aria-label={newLabel}
              data-tooltip={newLabel}
              onClick={onNew}
            >
              <Plus size={18} />
            </button>
          )}
          <button
            className="p-2 rounded hover:bg-surface"
            aria-label="Expand sidebar"
            data-tooltip="Expand sidebar"
            onClick={onToggleCollapsed}
          >
            <PanelLeftOpen size={18} />
          </button>
        </>
      )}
      <PersonaMenu collapsed onOpenSettings={onOpenSettings} onOpenArchive={onOpenArchive} />
    </>
  );
}

const SLOT_MODES: ReadonlySet<string> = new Set(["chats", "live", "workspaces", "agents", "workflows", "steps", "iq"]);

/** The body of a section with its own list, `undefined` for the topic tree. */
function sectionBody(mode: SidebarMode, slots: SidebarSlots, activeSection: SectionPlugin | null): ReactNode | undefined {
  if (SLOT_MODES.has(mode)) return slots[mode as keyof SidebarSlots];
  if (activeSection) return slots.plugin;
  // A plugin section whose bundle hasn't arrived yet. Render nothing rather
  // than flashing the topic tree under someone else's route.
  if (!CORE_MODE_KEYS.has(mode)) return null;
  return undefined;
}

export function Sidebar({
  nav,
  topics,
  streamingTopicIds,
  reminders: remindersCtl,
  slots,
  collapsed,
  onToggleCollapsed,
  onOpenGlobalSettings,
  onOpenArchive,
  onManageCollections,
  narrow = false,
  onClose,
}: Props) {
  const {
    mode,
    atHome = false,
    onGoHome,
    onOpenPalette,
    onModeChange,
    onNew,
    unreadByMode,
    liveEnabled = true,
    pluginSections = EMPTY_SECTIONS,
  } = nav;
  const { reminders, handleReminderSelect, handleReminderDone } = remindersCtl;
  const { collapsed: collapsedSections, toggle: toggleSection } = useCollapsedSections(
    "precursor:sidebar:collapsedSections",
  );
  const { width, onMouseDown: onResizeStart } = useResizableWidth({
    storageKey: "precursor:sidebar:width",
    defaultWidth: 288,
    min: 200,
    max: 520,
  });
  // Expanded-sidebar section navigation style. "rail" shows an always-visible
  // vertical icon rail (no section is hidden by width); "tabs" keeps the
  // horizontal, scrollable switcher. Persisted (and shared with the home rail)
  // so the choice sticks. Only affects the expanded layout — the collapsed
  // sidebar is always a rail.
  const [navStyle, setNavStyle] = useSidebarNavStyle();

  // User-reorderable section arrangement, shared by the vertical rail and the
  // horizontal tabs (both drive the same persisted order via drag & drop).
  const activeSection = pluginSections.find((s) => s.id === mode) ?? null;
  const { modeDefs, orderedModes, reorder: reorderSections } = useOrderedModes(pluginSections);
  const body = sectionBody(mode, slots, activeSection);

  const railFooter = (
    <RailFooter
      collapsed={collapsed}
      newLabel={supportsNew(mode, activeSection) ? newActionLabel(mode, activeSection) : null}
      onNew={onNew}
      onToggleCollapsed={onToggleCollapsed}
      onOpenSettings={onOpenGlobalSettings}
      onOpenArchive={onOpenArchive}
    />
  );

  return (
    <div className="flex h-full shrink-0">
      {(navStyle === "rail" || collapsed) && <SectionRail {...nav} footer={railFooter} />}
      {!collapsed && (
      <aside
        aria-label={`${modeDefs.find((def) => def.mode === mode)?.label ?? mode} sidebar`}
        className={`relative border-r border-border flex flex-col shrink-0 min-w-0${
          // Leaves a strip of scrim to tap; the section rail takes 3rem of the
          // drawer's total footprint, hence the modest share of the viewport.
          narrow ? " w-[min(17rem,68vw)]" : ""
        }`}
        style={narrow ? undefined : { width }}
      >
        {/* The drawer is sized to the viewport, so there's nothing to drag. */}
        {!narrow && <ResizeHandle onMouseDown={onResizeStart} />}
      <SidebarHeader
        mode={mode}
        atHome={atHome}
        activeSection={activeSection}
        navStyle={navStyle}
        onNavStyle={setNavStyle}
        narrow={narrow}
        onGoHome={onGoHome}
        onNew={onNew}
        onClose={onClose}
        onToggleCollapsed={onToggleCollapsed}
      />

      {/* Mode switcher: Topics ⟷ Chats ⟷ Files. Persona + settings stay
          visible at the bottom of the sidebar across every mode. Hidden in
          "rail" mode, where the vertical rail handles switching. */}
      {navStyle === "tabs" && (
        <ModeSwitcher
          mode={mode}
          onModeChange={onModeChange}
          atHome={atHome}
          unreadByMode={unreadByMode}
          liveEnabled={liveEnabled}
          onOpenPalette={onOpenPalette}
          orderedModes={orderedModes}
          onReorder={reorderSections}
        />
      )}

      {/* Fired reminders surface here across every mode until acknowledged. */}
      {reminders.length > 0 && (
        <div className="px-2 pt-2 border-b border-border">
          <SectionHeader
            icon={<AlarmClock size={11} />}
            label="Reminders"
            collapsed={collapsedSections.has("reminders")}
            onToggle={() => toggleSection("reminders")}
          />
          {!collapsedSections.has("reminders") && (
            <ul className="space-y-0.5 pb-2">
              {reminders.map((item) => (
                <ReminderRow
                  key={`reminder-${item.id}`}
                  item={item}
                  onSelect={handleReminderSelect}
                  onDone={handleReminderDone}
                />
              ))}
            </ul>
          )}
        </div>
      )}

      {body !== undefined ? (
        body
      ) : (
        <TopicTreePane
          topics={topics}
          reminders={remindersCtl}
          streamingTopicIds={streamingTopicIds}
          onManageCollections={onManageCollections}
          collapsedSections={collapsedSections}
          toggleSection={toggleSection}
        />
      )}

      {navStyle === "tabs" && (
        <div className="border-t border-border px-2 py-2">
          <PersonaMenu onOpenSettings={onOpenGlobalSettings} onOpenArchive={onOpenArchive} />
        </div>
      )}
      </aside>
      )}
    </div>
  );
}
