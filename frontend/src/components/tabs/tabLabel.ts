import type { SidebarMode } from "../Sidebar";
import { resolveLoc } from "../../lib/routeSource";
import { isHomePath, parseAppRoute } from "../../lib/routes";
import { sectionLabel } from "../../lib/sections";
import { tabUrl, type Tab } from "../../lib/tabs";
import type { TabStatus } from "../../lib/tabStatus";

/** The section a tab is on, or null on the home launcher. */
export function tabMode(tab: Tab): SidebarMode | null {
  const loc = resolveLoc(tabUrl(tab));
  return isHomePath(loc) ? null : parseAppRoute(loc).mode;
}

/** The tab's label: the most specific part of its page title, else its section. */
export function tabTitle(tab: Tab): string {
  const first = tab.title?.split(" · ")[0]?.trim();
  if (first) return first;
  const mode = tabMode(tab);
  return mode ? sectionLabel(mode) : "Home";
}

export const STATUS_DOT: Record<NonNullable<TabStatus>, { className: string; label: string }> = {
  waiting: { className: "bg-amber-500", label: "Waiting on you" },
  error: { className: "bg-red-500", label: "Failed" },
  streaming: { className: "bg-accent animate-pulse", label: "Working" },
  done: { className: "bg-emerald-500", label: "Finished" },
  unread: { className: "bg-sky-500", label: "Unread" },
};
