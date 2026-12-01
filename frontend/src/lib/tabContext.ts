import { createContext, useContext } from "react";

/**
 * The tab a subtree renders in (components/tabs/TabHost.tsx). Every mounted
 * tab stays mounted and runs its effects while hidden (CSS `hidden` + `inert`),
 * so a workspace reads these to act only while its tab is the one on screen.
 */
export const TabIdContext = createContext<string | null>(null);

/** Whether this tab is the one on screen; true outside tabs. */
export const ActiveTabContext = createContext(true);

export function useTabId(): string | null {
  return useContext(TabIdContext);
}

/**
 * Whether the tab this component is in is the one on screen. Window and
 * document key or pointer handlers in a workspace no-op while it is false, and
 * polling may pause; streams keep running.
 */
export function useIsActiveTab(): boolean {
  return useContext(ActiveTabContext);
}
