import { STATE_LABEL, type ShownState } from "./instanceState";

const DOT: Record<ShownState, string> = {
  running: "bg-green-500",
  stopped: "bg-gray-400",
  error: "bg-red-500",
  busy: "bg-amber-400 animate-pulse",
};

const BADGE: Record<ShownState, string> = {
  running: "bg-green-50 text-green-700 dark:bg-green-950 dark:text-green-400",
  stopped: "bg-surface text-muted",
  error: "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-400",
  busy: "bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-300",
};

export function StateDot({ state }: { state: ShownState }) {
  return (
    <span
      className={`inline-block h-2 w-2 shrink-0 rounded-full ${DOT[state]}`}
      role="img"
      aria-label={STATE_LABEL[state]}
      data-tooltip={STATE_LABEL[state]}
    />
  );
}

export function StateBadge({ state }: { state: ShownState }) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs ${BADGE[state]}`}>
      <span className={`inline-block h-1.5 w-1.5 rounded-full ${DOT[state]}`} aria-hidden="true" />
      {STATE_LABEL[state]}
    </span>
  );
}
