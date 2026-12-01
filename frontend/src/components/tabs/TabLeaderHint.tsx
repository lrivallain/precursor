import { useSyncExternalStore } from "react";
import { Z_INDEX } from "../../lib/constants";
import { LEADER_KEYS } from "../../lib/tabLeader";
import { leaderState } from "./useTabShortcuts";

/** After `t`: the keys that may follow, until one is pressed or the sequence times out. */
export function TabLeaderHint() {
  const armed = useSyncExternalStore(leaderState.subscribe, () => leaderState.armed);
  if (!armed) return null;
  return (
    <div
      role="status"
      aria-label="Tab shortcuts"
      className={`pointer-events-none fixed bottom-4 left-1/2 -translate-x-1/2 ${Z_INDEX.POPOVER} flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border bg-bg px-3 py-2 text-xs shadow-lg`}
    >
      <kbd className="rounded border border-border px-1.5 py-0.5 font-medium">t</kbd>
      {LEADER_KEYS.map(({ keys, label }) => (
        <span key={keys} className="flex items-center gap-1 text-muted">
          <kbd className="rounded border border-border px-1.5 py-0.5 font-medium text-text">{keys}</kbd>
          {label}
        </span>
      ))}
    </div>
  );
}
