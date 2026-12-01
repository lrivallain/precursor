import { allTabs, visibleIds } from "../../lib/panes";
import {
  finishedRunKey,
  statusTargetKey,
  tabStatus,
  tabTargetOf,
  useTabStatusSources,
  waitingTargets,
  type TabStatus,
} from "../../lib/tabStatus";
import { useIsNarrow } from "../../lib/useMediaQuery";
import { useTabs } from "./useTabs";

// The finished workflow run each target has shown, by target: its done or
// error dot is cleared once seen in any pane, until another run ends.
const seenRuns = new Map<string, string>();

/** Each tab's status dot, by tab id, in every pane. */
export function useTabStatuses(): Map<string, TabStatus> {
  const tabs = useTabs();
  const sources = useTabStatusSources();
  // As drawn: on phones only the focused pane is on screen.
  const narrow = useIsNarrow();
  const visible = narrow ? new Set([tabs.active().id]) : visibleIds(tabs.state());
  return new Map(
    allTabs(tabs.state()).map((tab) => {
      const target = tabTargetOf(tab);
      const key = statusTargetKey(tab);
      const run = finishedRunKey(target, sources);
      // Recorded while rendering: idempotent, and the dot never shows on a tab being looked at.
      if (run && visible.has(tab.id)) seenRuns.set(key, run);
      const status = run && seenRuns.get(key) === run ? null : tabStatus(target, sources);
      return [tab.id, status];
    }),
  );
}

/** How many targets wait on the user, each once; 0 with a single tab, so the title reads as before. */
export function useTabsWaiting(): number {
  const tabs = useTabs();
  const statuses = useTabStatuses();
  if (statuses.size < 2) return 0;
  return waitingTargets(allTabs(tabs.state()), statuses);
}
