import { workspaceRegistry } from "./workspaceRegistry";
import type { SidebarMode } from "../components/Sidebar";
import type { SearchResult } from "./types";

/** What the command palette does, each on the active workspace. */
export const paletteActions = {
  navigate: (mode: SidebarMode): void => void workspaceRegistry.dispatch((ws) => ws.changeMode(mode)),
  goHome: (): void => void workspaceRegistry.dispatch((ws) => ws.goHome()),
  openResult: (result: SearchResult, query: string): void =>
    void workspaceRegistry.dispatch((ws) => ws.openSearchResult(result, query)),
  openAgent: (id: number): void => void workspaceRegistry.dispatch((ws) => ws.openAgent(id)),
  newStepPlan: (): void => void workspaceRegistry.dispatch((ws) => ws.newStepPlan()),
  /** The search being highlighted in the active workspace, if any. */
  initialQuery: (): string => workspaceRegistry.dispatch((ws) => ws.paletteQuery()) ?? "",
};
