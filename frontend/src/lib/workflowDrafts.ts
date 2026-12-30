import { ON_GATEWAY, runOnError, type RunOn } from "./runOn";
import type {
  WorkflowStepContextMode,
  WorkflowStepErrorPolicy,
  WorkflowStepKind,
  WorkflowStepRejectPolicy,
} from "./types";

/** The draft model behind step authoring (see ``WorkflowStepEditor``). */

export interface DraftStep {
  key: string;
  /**
   * Where this step's brain comes from: an agent picked from the Agents section,
   * a reusable agent created here (which joins that section on save), or a
   * one-off prompt owned by the step. Only "existing" carries a reference —
   * the other two author a prompt, and the agent behind them is minted on save.
   */
  mode: "existing" | "new" | "inline";
  agentId: number | null;
  name: string;
  task: string;
  /** Name of the agent when authoring a reusable one; the referenced agent's own title otherwise. */
  title: string;
  model: string;
  kind: WorkflowStepKind;
  /** 1-based step number to retry on gate FAIL / approval reject; empty = previous. */
  onFail: string;
  /** Extra mandate for this step only, layered on the agent's objective. */
  instructions: string;
  /** What to do when this step fails or stalls. */
  onError: WorkflowStepErrorPolicy;
  /** Retry budget when onError is "retry". */
  maxRetries: number;
  /** Approval steps: what a rejection does next. */
  onReject: WorkflowStepRejectPolicy;
  /** What this step is fed. */
  contextMode: WorkflowStepContextMode;
  /** For "selected": comma-separated 1-based step numbers shown to the user. */
  contextSources: string;
  /** Capability overrides; null = inherit the agent's own setting. */
  useMcp: boolean | null;
  useSkills: boolean | null;
  useMemory: boolean | null;
  /**
   * MCP server allowlist. `null` = every enabled server (what a step did before
   * scoping existed); a list = only those; an *empty* list = no tools at all,
   * the same thing as `useMcp: false`. Tool schemas are a fixed per-turn context
   * cost, so narrowing this is how a step stops paying for tools it never calls.
   */
  mcpServers: string[] | null;
  /** Where the step's agent runs (#703); the gateway value inherits the agent's own place. */
  runOn: RunOn;
}

let draftSeq = 0;

/**
 * A blank step. It starts as an **inline** one-off rather than an empty agent
 * picker: writing what the step should do is the shortest path to a working
 * pipeline, and a step that deserves a reusable agent can say so afterwards.
 */
export function newDraft(): DraftStep {
  draftSeq += 1;
  return {
    key: `d${draftSeq}`,
    mode: "inline",
    agentId: null,
    name: "",
    task: "",
    title: "",
    model: "",
    kind: "inline",
    onFail: "",
    instructions: "",
    onError: "fail",
    maxRetries: 1,
    onReject: "rework",
    contextMode: "auto",
    contextSources: "",
    useMcp: null,
    useSkills: null,
    useMemory: null,
    mcpServers: null,
    runOn: ON_GATEWAY,
  };
}

/** Why a step's "Run on" can't be saved, or ``null`` (an approval runs nothing). */
export function stepHostError(step: DraftStep): string | null {
  return step.kind === "approval" ? null : runOnError(step.runOn, null);
}

/** A step's ``satellite`` and ``satellite_folder`` in the API payload; none for an approval. */
export function stepHost(step: DraftStep): {
  satellite: string | null;
  satellite_folder: string | null;
} {
  if (step.kind === "approval" || !step.runOn.satellite) return { satellite: null, satellite_folder: null };
  return {
    satellite: step.runOn.satellite,
    satellite_folder: step.runOn.folder,
  };
}
