import { searchResultUrl } from "./routes";
import { existingTabsStore } from "./tabsStore";
import { activateTabShowing, dispatchToTab } from "./useWorkspaceEvents";
import { workspaceRegistry } from "./workspaceRegistry";
import type { SidebarMode } from "../components/Sidebar";
import type { TabTarget } from "./tabs";
import type { SearchResult } from "./types";

// A hit already open in another tab activates that tab.
const RESULT_KINDS: Partial<Record<SearchResult["section"], TabTarget["kind"]>> = {
  topics: "topic",
  chats: "chat",
  agents: "agent",
};

/** What the command palette does, each on the active workspace. */
export const paletteActions = {
  navigate: (mode: SidebarMode): void => void workspaceRegistry.dispatch((ws) => ws.changeMode(mode)),
  goHome: (): void => void workspaceRegistry.dispatch((ws) => ws.goHome()),
  openResult: (result: SearchResult, query: string): void => {
    // A hit open in another tab: bring that tab up, then highlight the search there.
    const kind = RESULT_KINDS[result.section];
    const tab = kind ? existingTabsStore()?.findTarget({ kind, id: result.entity_id }) : undefined;
    if (tab) {
      existingTabsStore()!.activate(tab.id);
      dispatchToTab(tab.id, (ws) => void ws.openSearchResult(result, query));
      return;
    }
    void workspaceRegistry.dispatch((ws) => ws.openSearchResult(result, query));
  },
  openAgent: (id: number): void => {
    if (!activateTabShowing({ kind: "agent", id })) void workspaceRegistry.dispatch((ws) => ws.openAgent(id));
  },
  /** ⌘-click on a hit: a background tab on it, with its highlight (or the tab already showing it). */
  openResultInTab: (result: SearchResult, query: string): void => {
    const tabs = existingTabsStore();
    const url = searchResultUrl(result, query);
    if (!tabs || !url) return;
    // A tab already on it (its URL may be the readable path, the hit's is the
    // slug alone): leave it rather than open a duplicate.
    const kind = RESULT_KINDS[result.section];
    const target = kind ? { kind, id: result.entity_id } : null;
    const active = tabs.active().target;
    if (target && (tabs.findTarget(target) || (active?.kind === target.kind && active.id === target.id))) return;
    tabs.open(url, { background: true });
  },
  newStepPlan: (): void => void workspaceRegistry.dispatch((ws) => ws.newStepPlan()),
  /** The search being highlighted in the active workspace, if any. */
  initialQuery: (): string => workspaceRegistry.dispatch((ws) => ws.paletteQuery()) ?? "",
};
