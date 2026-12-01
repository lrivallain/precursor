import { finishedRunKey, tabStatus, tabTargetOf, useTabStatusSources, type TabStatus } from "../../lib/tabStatus";
import { useTabs } from "./useTabs";

// The finished workflow run each tab has shown, by tab id: its done or error
// dot is cleared once seen, until another run ends.
const seenRuns = new Map<string, string>();

/** Each tab's status dot, by tab id. */
export function useTabStatuses(): Map<string, TabStatus> {
  const tabs = useTabs();
  const sources = useTabStatusSources();
  const activeId = tabs.active().id;
  return new Map(
    tabs.tabs().map((tab) => {
      const target = tabTargetOf(tab);
      const run = finishedRunKey(target, sources);
      // Recorded while rendering: idempotent, and the dot never shows on the tab being looked at.
      if (run && tab.id === activeId) seenRuns.set(tab.id, run);
      const status = run && seenRuns.get(tab.id) === run ? null : tabStatus(target, sources);
      return [tab.id, status];
    }),
  );
}

/** How many tabs wait on the user; 0 with a single tab, so the title reads as before. */
export function useTabsWaiting(): number {
  const statuses = useTabStatuses();
  if (statuses.size < 2) return 0;
  return [...statuses.values()].filter((status) => status === "waiting").length;
}
