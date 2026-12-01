import { createContext, useContext } from "react";

/**
 * The tab a subtree renders in (components/tabs/TabHost.tsx). Every mounted
 * tab stays mounted and runs its effects while hidden (CSS `hidden` + `inert`),
 * so a workspace reads these to act only while its tab is the one on screen.
 */
export const TabIdContext = createContext<string | null>(null);

/** Whether this tab is the focused one: on screen in the focused pane; true outside tabs. */
export const ActiveTabContext = createContext(true);

/** Whether this tab is on screen, in any pane; true outside tabs. */
export const VisibleTabContext = createContext(true);

export function useTabId(): string | null {
  return useContext(TabIdContext);
}

/**
 * Whether the tab this component is in is the focused one: the tab on screen
 * in the focused pane, the one the keyboard acts on. Window and document key
 * or pointer handlers in a workspace (Escape, save, shortcuts) no-op while it
 * is false. Streams keep running.
 */
export function useIsActiveTab(): boolean {
  return useContext(ActiveTabContext);
}

/**
 * Whether the tab this component is in is on screen, focused or in another
 * pane. Polling, refreshing and mark-read follow this one: a pane beside the
 * focused one is looked at too.
 */
export function useIsVisibleTab(): boolean {
  return useContext(VisibleTabContext);
}

/**
 * A tab's workspace node (components/tabs/TabHost.tsx), for lookups that must
 * stay inside one tab now that several are on screen; the document outside tabs.
 */
export function tabRoot(tabId: string | null | undefined): ParentNode {
  if (!tabId || typeof document === "undefined") return document;
  return document.querySelector(`[data-pane-of][data-tab-id="${CSS.escape(tabId)}"]`) ?? document;
}
