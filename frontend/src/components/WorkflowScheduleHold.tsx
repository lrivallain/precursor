import { ShieldAlert } from "lucide-react";

/**
 * Why the workflow's last scheduled run didn't start (a definition file waits
 * for review, or couldn't be read). Renders nothing once a run has started.
 */
export function WorkflowScheduleHold({ reason }: { reason: string | null | undefined }) {
  if (!reason) return null;
  const detail = `The last scheduled run didn't start:\n${reason}`;
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300"
      data-tooltip={detail}
      aria-label={detail}
      role="status"
    >
      <ShieldAlert size={10} aria-hidden />
      Scheduled run held
    </span>
  );
}
