import { Check, X } from "lucide-react";
import { useEffect, useState } from "react";
import { errorMessage } from "../lib/pywebviewBridge";
import { LIMITS, type LimitKey } from "../lib/satellitePolicy";
import { proposalApi, type ProposalView, type Rights } from "./areaApi";
import { ARM_DELAY_MS, armed, restartOn } from "./armDelay";

const BUTTON =
  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50";

function rightsText(r: Rights): string {
  if (!r.read) return "not shared";
  return ["read", r.write ? "write" : null, r.commands ? "commands" : null, r.agents ? "agents" : null]
    .filter(Boolean)
    .join(", ");
}

/** When Approve's wait started: on focus, and again on any click or key before it is armed. */
function useFocusedSince(): number | null {
  const [since, setSince] = useState<number | null>(document.hasFocus() ? Date.now() : null);
  const [, tick] = useState(0);
  useEffect(() => {
    const on = (event: "focus" | "blur" | "input") => () => setSince((s) => restartOn(event, s, Date.now()));
    const onFocus = on("focus");
    const onBlur = on("blur");
    const onInput = on("input");
    window.addEventListener("focus", onFocus);
    window.addEventListener("blur", onBlur);
    // Captured first, so the click that would land on Approve resets it.
    window.addEventListener("pointerdown", onInput, true);
    window.addEventListener("keydown", onInput, true);
    const timer = setInterval(() => tick((n) => n + 1), ARM_DELAY_MS / 2);
    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("pointerdown", onInput, true);
      window.removeEventListener("keydown", onInput, true);
      clearInterval(timer);
    };
  }, []);
  return since;
}

/** A change the gateway's UI asked for, shown here for approval: only this page can approve it. */
export function ConfirmView({ id }: { id: string }) {
  const [proposal, setProposal] = useState<ProposalView | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const focusedSince = useFocusedSince();
  useEffect(() => {
    proposalApi.get(id).then(setProposal, (e: unknown) => setProblem(errorMessage(e)));
  }, [id]);
  const answer = (approve: boolean) => {
    const call = approve ? proposalApi.approve(id) : proposalApi.reject(id);
    call.then(
      () => setDone(approve ? "Approved: the change applies now." : "Rejected: nothing changed."),
      (e: unknown) => setProblem(errorMessage(e)),
    );
  };
  if (done) return <p role="status" className="text-sm">{done} You can close this window.</p>;
  if (problem) return <p className="text-sm text-red-500">{problem}</p>;
  if (!proposal) return <p className="text-sm text-muted">Loading…</p>;
  const { change } = proposal;
  const ready = armed(focusedSince, Date.now());
  return (
    <section className="space-y-4">
      <p className="text-sm">
        The gateway&apos;s window on this machine asks to share more. Approve only if you made this change.
      </p>
      <ul className="divide-y divide-border rounded-lg border border-border text-xs">
        {change.resume && <li className="p-3 font-semibold">Resume sharing with the gateway</li>}
        {change.paths.map((c) => (
          <li key={c.path} className="p-3">
            <span className="break-all font-mono">{c.path}</span>
            <span className={change.widening.includes(c.path) ? "ml-2 text-amber-700 dark:text-amber-400" : "ml-2 text-muted"}>
              {rightsText(c.before)} → {rightsText(c.after)}
            </span>
          </li>
        ))}
        {change.limits.map((c) => (
          <li key={c.key} className="p-3">
            {LIMITS[c.key as LimitKey]?.label ?? c.key}: {c.before} → {c.after}
          </li>
        ))}
      </ul>
      <div className="flex justify-end gap-2">
        <button type="button" className={BUTTON} onClick={() => answer(false)}>
          <X size={13} /> Reject
        </button>
        <button type="button" className={BUTTON} disabled={!ready} onClick={() => answer(true)}>
          <Check size={13} /> Approve
        </button>
      </div>
    </section>
  );
}
