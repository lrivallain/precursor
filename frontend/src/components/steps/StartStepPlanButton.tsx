import { useEffect, useState } from "react";
import { ListChecks, Loader2 } from "lucide-react";
import { apiErrorMessage } from "../../lib/api";
import { startStepPlanFromTopic } from "../../lib/stepPlans";

export interface StartStepPlan {
  busy: boolean;
  error: string | null;
  start: () => Promise<void>;
  dismissError: () => void;
}

/**
 * Split the topic's latest ask into a step plan and open it in Step by step.
 * The model proposes the first steps, so it runs for a while; a failure keeps
 * the (empty) plan server-side and is reported for 8 seconds.
 */
export function useStartStepPlan(topicId: number): StartStepPlan {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!error) return;
    const t = window.setTimeout(() => setError(null), 8000);
    return () => window.clearTimeout(t);
  }, [error]);

  async function start(): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await startStepPlanFromTopic(topicId);
    } catch (err) {
      setError(apiErrorMessage(err, "Couldn't split the ask into steps"));
    } finally {
      setBusy(false);
    }
  }

  return { busy, error, start, dismissError: () => setError(null) };
}

export const STEP_PLAN_BUSY_HINT = "Splitting the latest ask into steps…";

/** The failure popover, under whichever header control started the plan. */
export function StepPlanError({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <span
      role="alert"
      className="absolute right-0 top-full z-50 mt-1 w-72 max-w-[calc(100vw-1.5rem)] rounded-lg border border-red-500/40 bg-bg p-2.5 text-xs text-red-500 shadow-lg"
    >
      Couldn't start a step plan: {error} A plan may still exist in Step by step.
    </span>
  );
}

/** Topic header button for `useStartStepPlan`. */
export function StartStepPlanButton({ plan }: { plan: StartStepPlan }) {
  const { busy, error, start } = plan;
  const tooltip = busy
    ? STEP_PLAN_BUSY_HINT
    : "Step by step\nSplit the latest ask in this topic into steps, work each one, then consolidate an answer";

  return (
    <span className="relative shrink-0">
      <button
        type="button"
        className={`p-2 rounded hover:bg-surface ${error ? "text-red-500" : ""}`}
        aria-label="Step by step"
        aria-busy={busy}
        data-tooltip={tooltip}
        disabled={busy}
        onClick={() => void start()}
      >
        {busy ? <Loader2 size={18} className="animate-spin" /> : <ListChecks size={18} />}
      </button>
      <StepPlanError error={error} />
    </span>
  );
}
