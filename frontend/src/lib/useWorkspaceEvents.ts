import { useEffect } from "react";
import { OPEN_CHAT_EVENT, OPEN_TOPIC_EVENT, type OpenChatDetail, type OpenTopicDetail } from "./sideChats";
import { OPEN_STEP_PLAN_EVENT, type OpenStepPlanDetail } from "./stepPlans";
import { existingTabsStore } from "./tabsStore";
import type { TabTarget } from "./tabs";
import { subscribeOpenWorkspaceFile } from "./workspaceLink";
import { workspaceRegistry, type WorkspaceHandle } from "./workspaceRegistry";

export const OPEN_AGENT_EVENT = "precursor:open-agent";
export const MESSAGE_JUMP_EVENT = "precursor:message-jump";

// The app-level window events any component may fire (open a topic, a chat, an
// agent, a step plan or a workspace file; retry a message jump) go to the
// active workspace only, so a hidden workspace never switches section behind
// the user's back. Called once, by the app shell.
export function useWorkspaceEvents(): void {
  useEffect(() => installWorkspaceEvents(), []);
}

/** Activate the tab already showing `target`, if another tab does. */
export function activateTabShowing(target: TabTarget): boolean {
  const tabs = existingTabsStore();
  const tab = tabs?.findTarget(target);
  if (tab && tabs) tabs.activate(tab.id);
  return tab != null;
}

/**
 * Run `fn` on the workspace of tab `tabId` once it is the active one: a tab
 * just activated registers when its effects run, after this call returns.
 */
export function dispatchToTab(tabId: string, fn: (ws: WorkspaceHandle) => void): void {
  if (workspaceRegistry.activeId() === tabId) {
    workspaceRegistry.dispatch(fn);
    return;
  }
  const off = workspaceRegistry.subscribe(() => {
    if (workspaceRegistry.activeId() !== tabId) return;
    off();
    workspaceRegistry.dispatch(fn);
  });
}

/** Listen for the app-level window events; returns the cleanup. */
export function installWorkspaceEvents(): () => void {
  function onOpenTopic(e: Event): void {
    const id = (e as CustomEvent<OpenTopicDetail>).detail?.topicId;
    if (id == null || activateTabShowing({ kind: "topic", id })) return;
    workspaceRegistry.dispatch((ws) => ws.openTopic(id));
  }
  function onOpenChat(e: Event): void {
    const chat = (e as CustomEvent<OpenChatDetail>).detail?.chat;
    if (!chat || activateTabShowing({ kind: "chat", id: chat.id })) return;
    workspaceRegistry.dispatch((ws) => ws.openChat(chat));
  }
  function onOpenAgent(e: Event): void {
    const detail = (e as CustomEvent<{ id: number | null; topicId?: number } | null>).detail;
    if (detail?.id != null && activateTabShowing({ kind: "agent", id: detail.id })) return;
    workspaceRegistry.dispatch((ws) =>
      ws.openAgentEvent({ id: detail?.id ?? null, topicId: detail?.topicId }),
    );
  }
  function onMessageJump(): void {
    workspaceRegistry.dispatch((ws) => ws.messageJump());
  }
  function onOpenStepPlan(e: Event): void {
    const planId = (e as CustomEvent<OpenStepPlanDetail>).detail?.planId;
    if (planId == null) return;
    workspaceRegistry.dispatch((ws) => ws.openStepPlan(planId));
  }
  const listeners: [string, (e: Event) => void][] = [
    [OPEN_TOPIC_EVENT, onOpenTopic],
    [OPEN_CHAT_EVENT, onOpenChat],
    [OPEN_AGENT_EVENT, onOpenAgent],
    [MESSAGE_JUMP_EVENT, onMessageJump],
    [OPEN_STEP_PLAN_EVENT, onOpenStepPlan],
  ];
  for (const [name, fn] of listeners) window.addEventListener(name, fn);
  const offFile = subscribeOpenWorkspaceFile((detail) =>
    workspaceRegistry.dispatch((ws) => ws.openWorkspaceFile(detail)),
  );
  return () => {
    for (const [name, fn] of listeners) window.removeEventListener(name, fn);
    offFile();
  };
}
