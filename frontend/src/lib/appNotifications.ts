import { useEffect } from "react";
import { agentListStore } from "./agentListStore";
import { elicitationListStore, type Elicitation } from "./elicitationStore";
import { eventBus, type BusEvent } from "./events";
import { notifyIfUnfocused, notifyNow } from "./notifications";
import { reminderListStore } from "./reminderListStore";
import { settingsStore } from "./settingsStore";
import { topicTreeStore } from "./topicStores";
import { findTitle } from "./topicTree";
import type { AgentSession, ReminderItem } from "./types";
import { workspaceRegistry } from "./workspaceRegistry";

/**
 * The desktop notifications, fired once per app however many views are
 * mounted: the app shell calls `useAppNotifications` once. "The one the user
 * is looking at" is the active workspace's selection. The setting is read when
 * a notification would fire, not mirrored into a ref.
 */

function enabled(): boolean {
  return settingsStore.current()?.notifications_enabled ?? false;
}

// Workflow run states worth interrupting the user for, and what to say. Only
// terminal-ish transitions notify: a run advancing between steps is noise.
// `awaiting_approval` is the important one: the run is *blocked* on a human,
// so without a notification a background pipeline can wait indefinitely.
const WORKFLOW_NOTICES: Record<string, string> = {
  awaiting_approval: "⏸ Waiting for your approval to continue.",
  completed: "✅ Workflow finished.",
  failed: "⚠️ Workflow failed.",
};

/**
 * A finished topic turn, when enabled and the window isn't focused. Skips the
 * topic selected in a workspace on screen while the window has focus.
 */
export function notifyTopicReply(topicId: number): void {
  if (!enabled()) return;
  if (workspaceRegistry.someVisible((ws) => ws.selectedTopicId() === topicId) && document.hasFocus()) return;
  notifyIfUnfocused({
    title: findTitle(topicTreeStore.list() ?? [], topicId) ?? "Precursor",
    body: "A new reply is ready.",
    tag: `precursor-topic-${topicId}`,
  });
}

// A scheduled workflow run its definition files refused (a review is pending).
// The server sends the reason once per new reason, so each one notifies; it
// shows even in a focused window, since the workflow won't run until someone acts.
function notifyScheduleHeld(workflowId: number, name: string | null, reason: string): void {
  if (!enabled()) return;
  const body = reason.length > 240 ? `${reason.slice(0, 239)}…` : reason;
  notifyNow({
    title: `${name?.trim() || "Workflow"}: scheduled run didn't start`,
    body,
    tag: `precursor-workflow-held-${workflowId}`,
  });
}

// A scheduled run parked on an approval nobody is there to give: say so,
// with the deadline after which it is denied.
function notifyParked(event: Extract<BusEvent, { type: "approval.parked" }>): void {
  if (!enabled()) return;
  if (workspaceRegistry.someVisible((ws) => ws.selectedTopicId() === event.topic_id) && document.hasFocus()) return;
  const what = event.count === 1 ? "1 tool call is" : `${event.count} tool calls are`;
  const until = event.expires_at
    ? ` Denied automatically at ${new Date(event.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.`
    : "";
  notifyIfUnfocused({
    title: `${event.title || "A scheduled run"} needs approval`,
    body: `${what} waiting for you.${until}`,
    tag: `precursor-approval-${event.topic_id}`,
  });
}

/** The notifier's memory of what it already saw, kept for one app mount. */
export function createAppNotifier() {
  // Previous per-agent unread counts and statuses, to spot background
  // completions and transitions INTO needs_approval. Null before the first load.
  let agentUnread: Map<number, number> | null = null;
  let agentStatus: Map<number, string> | null = null;
  // Last notified state per workflow, so the repeated `workflow.changed`
  // events a run emits don't notify twice for the same transition.
  const workflowNotices = new Map<number, string>();
  // Reminder ids already seen as fired, so only newly fired ones notify.
  let seenFired = new Set<number>();
  // Questions from tool servers already seen, so each notifies once.
  let seenQuestions = new Set<string>();

  function agentsChanged(list: AgentSession[]): void {
    const selected = workspaceRegistry.dispatch((ws) => ws.selectedAgentId()) ?? null;
    if (enabled()) {
      if (agentUnread) notifyAgentReplies(list, agentUnread, selected);
      if (agentStatus) notifyAgentApprovals(list, agentStatus, selected);
    }
    agentUnread = new Map(list.map((a) => [a.id, a.unread_count ?? 0]));
    agentStatus = new Map(list.map((a) => [a.id, a.status]));
  }

  function workflowChanged(workflowId: number | null, status: string | null, name: string | null): void {
    if (workflowId == null || !status) return;
    const notice = WORKFLOW_NOTICES[status];
    if (!notice) {
      // Any other state (running, paused…) clears the marker so the *next*
      // completion of this workflow notifies again.
      workflowNotices.delete(workflowId);
      return;
    }
    if (workflowNotices.get(workflowId) === status) return;
    workflowNotices.set(workflowId, status);
    if (!enabled()) return;
    // An approval blocks the run, so it's worth showing even when the app is
    // focused; the other outcomes only interrupt an unfocused window.
    const notify = status === "awaiting_approval" ? notifyNow : notifyIfUnfocused;
    notify({ title: name?.trim() || "Workflow", body: notice, tag: `precursor-workflow-${workflowId}` });
  }

  function remindersLoaded(items: ReminderItem[]): void {
    if (enabled()) {
      for (const item of items) {
        if (seenFired.has(item.id)) continue;
        notifyIfUnfocused({
          title: item.title,
          body: item.note?.trim() ? `⏰ ${item.note.trim()}` : "⏰ Reminder",
          tag: `precursor-reminder-${item.id}`,
        });
      }
    }
    seenFired = new Set(items.map((i) => i.id));
  }

  function elicitationsLoaded(items: Elicitation[]): void {
    if (enabled()) {
      for (const item of items) {
        if (seenQuestions.has(item.id)) continue;
        // Like an approval: the server holds its call open until someone answers.
        notifyIfUnfocused({
          title: `${item.server} asks`,
          body: item.message.length > 240 ? `${item.message.slice(0, 239)}…` : item.message,
          tag: `precursor-elicitation-${item.id}`,
        });
      }
    }
    seenQuestions = new Set(items.map((i) => i.id));
  }

  function busEvent(event: BusEvent): void {
    if (event.type === "approval.parked") {
      notifyParked(event);
    } else if (event.type === "stream.ended" && event.chat_id == null && event.topic_id != null) {
      // A turn finished elsewhere (another window or a scheduled task). The
      // driving window's own echo is filtered by client id, so this only
      // covers background completions.
      notifyTopicReply(event.topic_id);
    } else if (event.type === "workflow.changed") {
      if (event.workflow_id != null && event.workflow_message) {
        notifyScheduleHeld(event.workflow_id, event.workflow_name ?? null, event.workflow_message);
      }
      workflowChanged(event.workflow_id ?? null, event.workflow_status ?? null, event.workflow_name ?? null);
    }
  }

  return { agentsChanged, workflowChanged, remindersLoaded, elicitationsLoaded, busEvent };
}

// Sessions whose unread grew since the last load (a background or scheduled
// agent produced a new reply), except the one selected.
function notifyAgentReplies(list: AgentSession[], before: Map<number, number>, selected: number | null): void {
  for (const a of list) {
    if (a.unread_count > (before.get(a.id) ?? 0) && a.id !== selected) {
      notifyIfUnfocused({ title: a.title, body: "Agent has a new update.", tag: `precursor-agent-${a.id}` });
    }
  }
}

// Out-of-band waiting signal: fire once when an agent transitions INTO
// needs_approval, even if the user is looking at another part of the app, so a
// blocked background agent never stalls unnoticed. Clicking jumps to it.
function notifyAgentApprovals(list: AgentSession[], before: Map<number, string>, selected: number | null): void {
  for (const a of list) {
    const was = before.get(a.id);
    if (a.status !== "needs_approval" || was == null || was === "needs_approval" || a.id === selected) continue;
    const detail = a.pending_permission?.title;
    notifyNow({
      title: `🔔 ${a.title} needs approval`,
      body: detail ? `Waiting on: ${detail}` : "An agent is blocked waiting for you.",
      tag: `precursor-agent-approval-${a.id}`,
      requireInteraction: true,
      onClick: () => workspaceRegistry.dispatch((ws) => ws.showAgent(a.id)),
    });
  }
}

/** Fire the app's desktop notifications. Call once, from the app shell. */
export function useAppNotifications(): void {
  useEffect(() => {
    const notifier = createAppNotifier();
    eventBus.start();
    const offBus = eventBus.subscribe(notifier.busEvent);
    // Every load of the shared lists, whichever view asked for it.
    const offAgents = agentListStore.onLoaded((list) => notifier.agentsChanged(list));
    const offReminders = reminderListStore.onLoaded((items) => notifier.remindersLoaded(items));
    const offQuestions = elicitationListStore.onLoaded((items) => notifier.elicitationsLoaded(items));
    // Read for the whole app's life, so the store follows the bus for the tab dots too.
    const offQuestionsRead = elicitationListStore.subscribe(() => {});
    void elicitationListStore.loadShared().catch(() => {});
    return () => {
      offBus();
      offAgents();
      offReminders();
      offQuestions();
      offQuestionsRead();
    };
  }, []);
}
