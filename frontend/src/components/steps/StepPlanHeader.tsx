import { useContext, useLayoutEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Archive, ArrowRight, Check, ClipboardCheck, FileCheck2, Lightbulb, Link2, Link2Off, RotateCcw, Trash2, X } from "lucide-react";
import { api, apiErrorMessage } from "../../lib/api";
import { PLAN_STAGES, autoHasWork, planNext, planProgress, planStage } from "../../lib/stepPlans";
import { openChatById, openTopic } from "../../lib/sideChats";
import type { StepPlan } from "../../lib/types";
import { useConfirm } from "../ConfirmDialog";
import { InlineTitle } from "../InlineTitle";
import { Markdown } from "../Markdown";
import { ScoreChip } from "./AssessmentPanel";
import { AutomationBar } from "./AutomationBar";
import { LinkTopicDialog } from "./LinkTopicDialog";
import { dropPlanDrafts } from "../../lib/stepDrafts";
import { TabIdContext } from "../../lib/tabContext";
import { stepsHeaderSlotId } from "./StepsSectionParts";
import { OverflowMenu, type MenuItem } from "../OverflowMenu";
import {
  BTN_PRIMARY,
  ErrorBanner,
  PlanStatusPill,
  ProvisionalBadge,
  StaleBadge,
} from "./StepUi";
import type { StepSelection } from "./WorkingView";

type Mutate = <T>(action: () => Promise<T>) => Promise<T | undefined>;

/** Where the plan is in its life, as a short trail: the current stage is bold, earlier ones are ticked. */
function StageTrail({ plan }: { plan: StepPlan }) {
  const current = planStage(plan);
  const at = PLAN_STAGES.findIndex((s) => s.id === current);
  return (
    <>
    <span
      className={`hidden shrink-0 text-xs font-semibold md:inline min-[1900px]:hidden ${
        current === "done" ? "text-emerald-700 dark:text-emerald-300" : "text-sky-700 dark:text-sky-300"
      }`}
    >
      {current === "done" ? "Done" : PLAN_STAGES[at]?.label}
    </span>
    <ol className="hidden shrink-0 items-center gap-1 text-xs min-[1900px]:flex" aria-label="Plan progress" data-testid="stage-trail">
      {PLAN_STAGES.map((stage, i) => {
        const past = i < at || current === "done";
        const active = i === at && current !== "done";
        return (
          <li
            key={stage.id}
            aria-current={active ? "step" : undefined}
            className={`flex items-center gap-1 ${
              active ? "font-semibold text-sky-700 dark:text-sky-300" : past ? "text-emerald-700 dark:text-emerald-300" : "text-muted"
            }`}
          >
            {i > 0 && <span className="text-muted/50">›</span>}
            {past && <Check size={11} aria-hidden />}
            {stage.label}
          </li>
        );
      })}
    </ol>
    </>
  );
}

/**
 * The plan's top bar: title, where it is in its life, the one thing to do
 * next, the automation mode, and a "Plan tools" menu for the rest.
 */
export function StepPlanHeader({
  plan,
  mutate,
  onDeleted,
  onSelect,
}: {
  plan: StepPlan;
  mutate: Mutate;
  onDeleted: () => void;
  onSelect: (selection: StepSelection) => void;
}) {
  const confirm = useConfirm();
  const [review, setReview] = useState<string | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [linking, setLinking] = useState(false);
  const { done, total } = planProgress(plan);
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const tabId = useContext(TabIdContext);
  useLayoutEffect(() => setSlot(document.getElementById(stepsHeaderSlotId(tabId))), [tabId]);
  const next = planNext(plan);
  const running = plan.auto_state === "running";
  const archived = plan.archived_at != null;

  async function runReview(): Promise<void> {
    setReviewError(null);
    try {
      setReview((await api.stepPlans.review(plan.id)).text);
    } catch (err) {
      setReviewError(apiErrorMessage(err, "The review failed."));
    }
  }

  async function remove(): Promise<void> {
    const ok = await confirm({
      title: "Delete this step plan?",
      message: `“${plan.title}” will be deleted with all its steps, artifacts, chats and final output. The source conversation is not touched.`,
      confirmLabel: "Delete plan",
      variant: "danger",
    });
    if (!ok) return;
    const result = await mutate(async () => {
      await api.stepPlans.remove(plan.id);
      return true;
    });
    if (result) {
      dropPlanDrafts(plan.id);
      onDeleted();
    }
  }

  async function archive(): Promise<void> {
    const result = await mutate(async () => {
      await api.stepPlans.archive(plan.id);
      return true;
    });
    if (result) onDeleted();
  }

  async function restore(): Promise<void> {
    await mutate(() => api.stepPlans.unarchive(plan.id));
  }

  const working = plan.status !== "drafting" && plan.status !== "cancelled";
  const tools: MenuItem[] = archived ? [
    { label: "Restore plan", icon: RotateCcw, onSelect: restore },
    { label: "Delete plan", icon: Trash2, danger: true, separated: true, onSelect: remove },
  ] : [
    {
      label: "Suggest missing steps",
      icon: Lightbulb,
      onSelect: async () => {
        await mutate(() => api.stepPlans.suggestMissing(plan.id));
      },
      disabledReason: plan.steps.length === 0 ? "Add steps first" : undefined,
    },
    {
      label: "Review the plan",
      icon: ClipboardCheck,
      onSelect: runReview,
      disabledReason: plan.steps.length === 0 ? "Add steps first" : undefined,
    },
    ...(working
      ? [{ label: "Open the final output", icon: FileCheck2, onSelect: () => onSelect("final") } satisfies MenuItem]
      : []),
    {
      label: plan.source_topic_id != null ? "Change the topic…" : plan.source_chat_id != null ? "Change source to a topic…" : "Link a topic…",
      icon: Link2,
      separated: true,
      onSelect: () => setLinking(true),
    },
    ...(plan.source_topic_id != null
      ? [
          {
            label: "Unlink the topic",
            icon: Link2Off,
            onSelect: async () => {
              await mutate(() => api.stepPlans.update(plan.id, { source_topic_id: null }));
            },
          } satisfies MenuItem,
        ]
      : []),
    ...(plan.source_chat_id != null
      ? [
          {
            label: "Unlink the chat",
            icon: Link2Off,
            onSelect: async () => {
              await mutate(() => api.stepPlans.update(plan.id, { source_chat_id: null }));
            },
          } satisfies MenuItem,
        ]
      : []),
    {
      label: "Archive plan",
      icon: Archive,
      separated: true,
      onSelect: archive,
      disabledReason: running ? "Pause the run and wait for it to finish first" : undefined,
    },
    { label: "Delete plan", icon: Trash2, danger: true, onSelect: remove },
  ];

  const bar = (
    <div className="flex min-w-0 flex-1 items-center gap-2" data-testid="plan-header">
      <div className="flex min-w-0 flex-1 items-center gap-2 overflow-x-auto">
        {archived ? (
          <span className="min-w-32 flex-1 truncate font-medium">{plan.title}</span>
        ) : (
          <InlineTitle
            title={plan.title}
            onRename={(title) => void mutate(() => api.stepPlans.update(plan.id, { title }))}
            className="min-w-32 flex-1 truncate font-medium"
            inputClassName="min-w-0 flex-1 rounded border border-accent/60 bg-bg px-1.5 py-0.5 font-medium outline-none"
          />
        )}
        {archived && (
          <span className="shrink-0 rounded-full bg-slate-500/15 px-2 py-0.5 text-xs text-muted">Archived</span>
        )}
        {plan.status === "drafting" || plan.status === "cancelled" ? (
          <PlanStatusPill status={plan.status} />
        ) : (
          <StageTrail plan={plan} />
        )}
        {plan.final_provisional && (plan.final_output ?? "").trim() !== "" && <ProvisionalBadge />}
        {plan.final_stale && <StaleBadge />}
        {plan.assessment?.scope === "final" && (
          <button
            type="button"
            className="inline-flex shrink-0 items-center gap-1 rounded-full text-xs text-muted hover:text-fg"
            onClick={() => onSelect("final")}
            aria-label={`Open final output, score ${plan.assessment.score} out of 100${plan.assessment_stale ? ", out of date" : ""}`}
            data-tooltip="Open the final output assessment"
            data-testid="final-score"
          >
            Final <ScoreChip assessment={plan.assessment} stale={plan.assessment_stale} />
          </button>
        )}
        {working && (
          <span className="hidden shrink-0 text-xs tabular-nums text-muted md:inline" data-tooltip="Steps approved">
            {done}/{total} approved
          </span>
        )}
        {!archived && plan.source_topic_id == null && plan.source_chat_id == null && (
          <button
            type="button"
            onClick={() => setLinking(true)}
            className="hidden shrink-0 items-center gap-1 rounded-full border border-dashed border-border px-2.5 py-0.5 text-xs text-muted hover:border-accent/60 hover:text-accent lg:inline-flex"
            data-tooltip="Link a topic: its discussion becomes context, and the final output can be sent back to it"
          >
            <Link2 size={12} /> Link a topic
          </button>
        )}
        {plan.source_topic_id != null && (
          <button
            type="button"
            onClick={() => openTopic(plan.source_topic_id!)}
            className="hidden max-w-[14rem] shrink truncate rounded-full border border-accent/30 bg-accent/[0.06] px-2.5 py-0.5 text-xs text-accent underline-offset-2 hover:border-accent/60 hover:bg-accent/10 hover:underline lg:inline"
            data-tooltip={`Go to the topic this plan came from\n${plan.source_topic_title ?? ""}`}
          >
            {plan.source_topic_title ?? "Source topic"}
          </button>
        )}
        {plan.source_chat_id != null && (
          <button
            type="button"
            onClick={() => void mutate(async () => { await openChatById(plan.source_chat_id!); return true; })}
            className="hidden max-w-[14rem] shrink truncate rounded-full border border-accent/30 bg-accent/[0.06] px-2.5 py-0.5 text-xs text-accent underline-offset-2 hover:border-accent/60 hover:bg-accent/10 hover:underline lg:inline"
            data-tooltip={`Go to the chat this plan came from\n${plan.source_chat_title ?? ""}`}
          >
            {plan.source_chat_title ?? "Source chat"}
          </button>
        )}
        {!archived && plan.status !== "cancelled" && (
          <AutomationBar plan={plan} mutate={mutate} canRun={autoHasWork(plan)} />
        )}
        {!archived && next && !running && plan.status !== "done" && (
          <button
            type="button"
            className={`${BTN_PRIMARY} shrink-0 whitespace-nowrap`}
            onClick={() => onSelect(next.target)}
            data-testid="plan-next"
            data-tooltip="The next thing to do on this plan"
          >
            {next.label} <ArrowRight size={14} />
          </button>
        )}
      </div>
      <OverflowMenu items={tools} label="Plan tools" />
    </div>
  );

  const linkDialog = linking && (
    <LinkTopicDialog
      plan={plan}
      onClose={() => setLinking(false)}
      onLink={async (topicId) => (await mutate(() => api.stepPlans.update(plan.id, { source_topic_id: topicId }))) !== undefined}
    />
  );

  const hasBody = reviewError !== null || review !== null;
  return (
    <>
      {linkDialog}
      {slot ? createPortal(bar, slot) : <div className="border-b border-border px-5 py-3">{bar}</div>}
      {hasBody && (
        <div className="border-b border-border px-5 pb-3">
          {reviewError && (
            <div className="mt-3">
              <ErrorBanner message={reviewError} onDismiss={() => setReviewError(null)} />
            </div>
          )}
          {review !== null && (
            <section className="mt-3 rounded-xl border border-border bg-surface p-4" aria-label="Plan review">
              <div className="mb-2 flex items-center gap-2">
                <h3 className="flex-1 text-sm font-semibold">Plan review</h3>
                <button
                  type="button"
                  onClick={() => setReview(null)}
                  className="rounded p-1 text-muted hover:bg-bg hover:text-fg"
                  aria-label="Dismiss the review"
                  data-tooltip="Dismiss"
                >
                  <X size={14} />
                </button>
              </div>
              <div className="max-h-72 overflow-y-auto">
                <Markdown>{review}</Markdown>
              </div>
            </section>
          )}
        </div>
      )}
    </>
  );
}
