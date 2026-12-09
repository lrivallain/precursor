import type * as Api from "./generated/apiTypes";
import { discussionPermalink } from "./routes";

/** A conversation as the sub-session API reports it: status, parent, children count. */
export type SubSession = Api.SubSessionStatus;
export type SubSessionRef = Api.SubSessionRef;
export type SubSessionStatusValue = SubSession["status"];

/** The dot colour and the words of a sub-session status. */
export function statusLook(status: SubSessionStatusValue): { dot: string; label: string } {
  switch (status) {
    case "running":
      return { dot: "bg-sky-500 animate-pulse", label: "Running" };
    case "queued":
      return { dot: "bg-slate-400", label: "Queued: waits for a free run slot" };
    case "needs_approval":
      return { dot: "bg-amber-500", label: "Waits for your approval" };
    case "blocked":
      return { dot: "bg-amber-500", label: "Blocked: asked a question" };
    case "failed":
      return { dot: "bg-red-500", label: "Failed" };
    case "cancelled":
      return { dot: "bg-slate-400", label: "Cancelled" };
    default:
      return { dot: "bg-emerald-500", label: "Done" };
  }
}

const KIND_LABEL: Record<SubSessionRef["kind"], string> = { chat: "Chat", topic: "Topic", agent: "Agent" };

/** The in-app address of a sub-session (or its parent). */
export function subSessionPath(ref: SubSessionRef): string {
  return discussionPermalink(ref.kind, ref.conversation_id);
}

/** The hover hint of a sub-session chip. */
export function subSessionHint(session: SubSession): string {
  return `${KIND_LABEL[session.kind]} · ${statusLook(session.status).label}\n${session.title}`;
}

/** "2 running · 1 done": how a parent's children are doing, busiest first. */
export function childrenSummary(children: SubSession[]): string {
  const order: SubSessionStatusValue[] = [
    "running",
    "queued",
    "needs_approval",
    "blocked",
    "failed",
    "cancelled",
    "idle",
  ];
  const words: Record<SubSessionStatusValue, string> = {
    running: "running",
    queued: "queued",
    needs_approval: "waiting for approval",
    blocked: "blocked",
    failed: "failed",
    cancelled: "cancelled",
    idle: "done",
  };
  const counts = new Map<SubSessionStatusValue, number>();
  for (const child of children) counts.set(child.status, (counts.get(child.status) ?? 0) + 1);
  return order
    .filter((s) => counts.has(s))
    .map((s) => `${counts.get(s)} ${words[s]}`)
    .join(" · ");
}
