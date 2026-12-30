import { useSyncExternalStore } from "react";
import { agentListStore } from "./agentListStore";
import { resolveLoc } from "./routeSource";
import { parseAppRoute } from "./routes";
import { chatListStore } from "./chatListStore";
import { elicitationListStore, elicitationsOf } from "./elicitationStore";
import { streamStore, convKey } from "./streamStore";
import { topicTreeStore } from "./topicStores";
import { findNode } from "./topicTree";
import { tabUrl, targetKey, type Tab, type TabTarget } from "./tabs";
import { workflowListStore } from "./workflowListStore";
import type { AgentSession, Chat, TopicNode, Workflow } from "./types";

/** What a tab's dot says, most urgent first. */
export type TabStatus = "waiting" | "error" | "streaming" | "done" | "unread" | null;

export interface TabStatusSources {
  isStreaming: (key: string) => boolean;
  approvals: (key: string) => number;
  /** Questions tool servers wait on in a conversation (#730). */
  elicitations?: (kind: "topic" | "chat", id: number) => number;
  tree: TopicNode[];
  chats: Chat[];
  agents: AgentSession[];
  workflows: Workflow[];
}

function conversationStatus(s: TabStatusSources, key: string, waiting: number, unread: number): TabStatus {
  if (waiting > 0 || s.approvals(key) > 0) return "waiting";
  if (s.isStreaming(key)) return "streaming";
  return unread > 0 ? "unread" : null;
}

/** Questions tool servers wait on in a conversation. */
function questions(s: TabStatusSources, kind: "topic" | "chat", id: number): number {
  return s.elicitations?.(kind, id) ?? 0;
}

function agentStatus(agent: AgentSession | undefined): TabStatus {
  if (!agent) return null;
  if (agent.status === "needs_approval" || agent.status === "blocked") return "waiting";
  if (agent.status === "running" || agent.status === "pending") return "streaming";
  if (agent.unread_count > 0) return agent.status === "idle" ? "unread" : "done";
  return null;
}

const WORKFLOW_STATUS: Partial<Record<Workflow["status"], TabStatus>> = {
  awaiting_approval: "waiting",
  running: "streaming",
  completed: "done",
  failed: "error",
};

function workflowStatus(workflow: Workflow | undefined): TabStatus {
  return workflow ? (WORKFLOW_STATUS[workflow.status] ?? null) : null;
}

/**
 * A finished workflow run, as a key that changes with every run: a tab that
 * has shown it drops its done or error dot until the next run ends. Null when
 * the target is not a finished workflow.
 */
export function finishedRunKey(target: TabTarget | null, s: TabStatusSources): string | null {
  if (target?.kind !== "workflow") return null;
  const w = s.workflows.find((x) => x.id === target.id);
  if (!w || (w.status !== "completed" && w.status !== "failed")) return null;
  return `${w.id}:${w.status}:${w.run_count}:${w.finished_at ?? ""}`;
}

/** What a tab shows: the target its workspace reported, else a workflow read from its URL. */
export function tabTargetOf(tab: Tab): TabTarget | null {
  if (tab.target) return tab.target;
  const route = parseAppRoute(resolveLoc(tabUrl(tab)));
  return route.mode === "workflows" && route.workflowRef != null ? { kind: "workflow", id: route.workflowRef } : null;
}

/** What a tab shows, as one key: two copies of a target (side by side) share it. */
export function statusTargetKey(tab: Tab): string {
  const t = tabTargetOf(tab);
  return t ? `${t.kind}:${t.id}` : targetKey(tabUrl(tab));
}

/** How many targets wait on the user, each counted once whatever the copies. */
export function waitingTargets(tabs: Tab[], statuses: ReadonlyMap<string, TabStatus>): number {
  return new Set(tabs.filter((t) => statuses.get(t.id) === "waiting").map(statusTargetKey)).size;
}

/** The status of what a tab shows, from the shared stores. */
export function tabStatus(target: TabTarget | null, s: TabStatusSources): TabStatus {
  if (!target) return null;
  switch (target.kind) {
    case "topic": {
      const node = findNode(s.tree, target.id);
      const key = convKey("topic", target.id);
      const waiting = (node?.pending_approvals ?? 0) + questions(s, "topic", target.id);
      return conversationStatus(s, key, waiting, node?.unread_count ?? 0);
    }
    case "chat": {
      const chat = s.chats.find((c) => c.id === target.id);
      const waiting = questions(s, "chat", target.id);
      return conversationStatus(s, convKey("chat", target.id), waiting, chat?.unread_count ?? 0);
    }
    case "agent":
      return agentStatus(s.agents.find((a) => a.id === target.id));
    case "workflow":
      return workflowStatus(s.workflows.find((w) => w.id === target.id));
  }
}

function liveSources(): TabStatusSources {
  return {
    isStreaming: (key) => streamStore.isStreaming(key),
    approvals: (key) => streamStore.approvals(key).length,
    elicitations: (kind, id) => elicitationsOf(elicitationListStore.list(), kind, id).length,
    tree: topicTreeStore.list() ?? [],
    chats: chatListStore.list() ?? [],
    agents: agentListStore.list() ?? [],
    workflows: workflowListStore.list() ?? [],
  };
}

const STORES = [
  streamStore,
  topicTreeStore,
  chatListStore,
  agentListStore,
  workflowListStore,
  elicitationListStore,
];

function subscribeAll(listener: () => void): () => void {
  const offs = STORES.map((store) => store.subscribe(listener));
  return () => offs.forEach((off) => off());
}

function snapshotAll(): string {
  return STORES.map((store) => store.getSnapshot()).join(".");
}

/** Re-render on any change of the stores the dots read; returns the reader. */
export function useTabStatusSources(): TabStatusSources {
  useSyncExternalStore(subscribeAll, snapshotAll);
  return liveSources();
}
