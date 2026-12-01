import { tabStatus, tabTargetOf, useTabStatusSources, type TabStatus } from "../../lib/tabStatus";
import { useTabs } from "./useTabs";

/** Each tab's status dot, by tab id. */
export function useTabStatuses(): Map<string, TabStatus> {
  const tabs = useTabs();
  const sources = useTabStatusSources();
  return new Map(tabs.tabs().map((tab) => [tab.id, tabStatus(tabTargetOf(tab), sources)]));
}

/** How many tabs wait on the user; 0 with a single tab, so the title reads as before. */
export function useTabsWaiting(): number {
  const statuses = useTabStatuses();
  if (statuses.size < 2) return 0;
  return [...statuses.values()].filter((status) => status === "waiting").length;
}
