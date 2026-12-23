import { useReducer } from "react";
import { useTabInterval } from "../lib/useTabInterval";
import { nextRunLabel } from "../lib/workflows";

/** "Next run in 12 min" / "Next run tomorrow at 09:00", the full date on hover. */
export function WorkflowNextRun({ at }: { at: string | null }) {
  // The timer only re-renders, so the countdown and "today"/"tomorrow" stay
  // current; the label reads the clock at render, so a new `at` is right at once.
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useTabInterval(tick, 30_000, at != null);
  if (!at) return null;
  return (
    <span className="ml-auto text-[11px] text-muted" data-tooltip={new Date(at).toLocaleString()}>
      Next run {nextRunLabel(at) || "soon"}
    </span>
  );
}
