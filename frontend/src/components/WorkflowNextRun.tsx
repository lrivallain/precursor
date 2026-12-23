import { useState } from "react";
import { useTabInterval } from "../lib/useTabInterval";
import { nextRunLabel } from "../lib/workflows";

/** "Next run in 12 min" / "Next run tomorrow at 09:00", the full date on hover. */
export function WorkflowNextRun({ at }: { at: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  // Keeps the countdown and "today"/"tomorrow" current while the view stays open.
  useTabInterval(() => setNow(Date.now()), 30_000, at != null);
  if (!at) return null;
  return (
    <span className="ml-auto text-[11px] text-muted" data-tooltip={new Date(at).toLocaleString()}>
      Next run {nextRunLabel(at, now) || "soon"}
    </span>
  );
}
