import { useMemo, type ComponentType } from "react";
import { Bot, FolderGit2, ListChecks, MessageSquare, MessagesSquare, Radio, Sparkles, Workflow as WorkflowIcon } from "lucide-react";
import type { SectionPlugin } from "../../lib/plugins";
import { SECTION_LABELS } from "../../lib/sections";
import { useSectionOrder } from "../../lib/useSectionOrder";
import type { SidebarMode } from "../Sidebar";

export type ModeDef = {
  mode: SidebarMode;
  label: string;
  Icon: ComponentType<{ size?: number; className?: string }>;
};

// Core's own sections, in their default arrangement. Plugin-contributed
// sections are appended in backend `order`, then the whole list is reordered by
// the user's persisted arrangement.
const CORE_MODES: ModeDef[] = [
  { mode: "topics", label: SECTION_LABELS.topics, Icon: MessagesSquare },
  { mode: "chats", label: SECTION_LABELS.chats, Icon: MessageSquare },
  { mode: "live", label: SECTION_LABELS.live, Icon: Radio },
  { mode: "workspaces", label: SECTION_LABELS.workspaces, Icon: FolderGit2 },
  { mode: "agents", label: SECTION_LABELS.agents, Icon: Bot },
  { mode: "workflows", label: SECTION_LABELS.workflows, Icon: WorkflowIcon },
  { mode: "steps", label: SECTION_LABELS.steps, Icon: ListChecks },
  { mode: "iq", label: SECTION_LABELS.iq, Icon: Sparkles },
];

// Stable empty default so a caller that passes no plugin sections doesn't
// churn the memo on every render.
export const EMPTY_SECTIONS: SectionPlugin[] = [];

// Which section keys belong to core. Anything else is a plugin's, which may not
// have finished loading yet — the guards above use this to tell "not a section"
// apart from "a section whose bundle is still in flight".
export const CORE_MODE_KEYS: ReadonlySet<string> = new Set(CORE_MODES.map((m) => m.mode));

/** Core sections plus every enabled plugin section, as switcher definitions. */
export function useModeDefs(pluginSections: SectionPlugin[]): ModeDef[] {
  return useMemo(
    () => [
      ...CORE_MODES,
      ...pluginSections.map((s) => ({ mode: s.id, label: s.label, Icon: s.icon })),
    ],
    [pluginSections],
  );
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

/** The switcher definitions in the user's persisted order, and how to reorder them. */
export function useOrderedModes(pluginSections: SectionPlugin[]) {
  const modeDefs = useModeDefs(pluginSections);
  const allModes = useMemo(() => modeDefs.map((m) => m.mode), [modeDefs]);
  const { order, reorder } = useSectionOrder(allModes);
  const orderedModes = useMemo(() => {
    const byKey = new Map(modeDefs.map((m) => [m.mode, m]));
    return order.flatMap((key) => {
      const def = byKey.get(key);
      return def ? [def] : [];
    });
  }, [order, modeDefs]);
  return { modeDefs, orderedModes, reorder };
}

// Label for the header "New" action, which is mode-aware. Plugin sections opt
// in by declaring a `newLabel`; without one they have no create affordance.
export function newActionLabel(mode: SidebarMode, section: SectionPlugin | null): string {
  switch (mode) {
    case "chats":
      return "New chat";
    case "live":
      return "New session";
    case "workspaces":
      return "New workspace";
    case "agents":
      return "New agent";
    case "workflows":
      return "New workflow";
    case "steps":
      return "New step plan";
    case "topics":
      return "New topic";
    default:
      return section?.newLabel ?? "New topic";
  }
}

// Whether a section offers a "New …" action at all. A plugin section opts in by
// providing `onNew` — the handler, not the label, since a labelled button with
// nothing behind it is worse than no button. Core's own sections always do.
export function supportsNew(mode: SidebarMode, section: SectionPlugin | null): boolean {
  if (section) return section.onNew != null;
  // IQ is a question box, not a list of things to create.
  return CORE_MODE_KEYS.has(mode) && mode !== "iq";
}
