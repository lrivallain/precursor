import { createContext } from "react";

/**
 * Where a workspace renders its sidebar: one slot at the window's left
 * (components/tabs/TabHost.tsx), filled by the focused pane's workspace, so
 * panes side by side share one sidebar. Null until the slot has mounted.
 */
export const SidebarSlotContext = createContext<HTMLElement | null>(null);
