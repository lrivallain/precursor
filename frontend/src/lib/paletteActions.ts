import { activateTabShowing } from "./useWorkspaceEvents";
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
    const kind = RESULT_KINDS[result.section];
    if (kind && activateTabShowing({ kind, id: result.entity_id })) return;
    void workspaceRegistry.dispatch((ws) => ws.openSearchResult(result, query));
  },
  openAgent: (id: number): void => {
    if (!activateTabShowing({ kind: "agent", id })) void workspaceRegistry.dispatch((ws) => ws.openAgent(id));
  },
  newStepPlan: (): void => void workspaceRegistry.dispatch((ws) => ws.newStepPlan()),
  /** The search being highlighted in the active workspace, if any. */
  initialQuery: (): string => workspaceRegistry.dispatch((ws) => ws.paletteQuery()) ?? "",
};
