import { useEffect, useRef } from "react";
import type { Emitter } from "../../lib/externalStore";
import { useIsActiveTab, useIsVisibleTab } from "../../lib/tabContext";
import { markRead } from "../../lib/useReadSync";
import { workspaceRegistry, type ArchiveHandlers, type WorkspaceHandle } from "../../lib/workspaceRegistry";
import type { Workspace } from "./useWorkspace";
import type { WorkspaceActions } from "./workspaceActions";

/**
 * Register this workspace with `workspaceRegistry`, so the app shell can reach
 * it while it is the active one. Rebuilt every render; the registry reads the
 * latest through a ref, so a call always sees the current state.
 */
export function useWorkspaceHandle(
  id: string,
  w: Workspace,
  actions: WorkspaceActions,
  jumps: Emitter,
): void {
  const handle: WorkspaceHandle = {
    currentlyViewed: w.currentlyViewed,
    streamComplete: (kind, id) =>
      kind === "chat" ? w.chats.handleStreamComplete(id) : w.topics.handleStreamComplete(id),
    changeMode: actions.changeMode,
    goHome: actions.goHome,
    openSearchResult: actions.openSearchResult,
    newFromShortcut: actions.newFromShortcut,
    askIQ: (question) => void actions.askIQ(question),
    openAgent: (id) => void w.agents.openAgent(id),
    newStepPlan: () => void actions.changeMode("steps").then(() => w.steps.startNew()),
    paletteQuery: () => (w.atHome ? "" : w.highlight.searchHighlight.trim()),
    collectionsChanged: () => void w.topics.refreshCollections(),
    archive: archiveHandlers(w),
    openTopic: w.topics.openFromEvent,
    openChat: w.chats.openFromEvent,
    openAgentEvent: w.agents.openFromEvent,
    messageJump: jumps.emit,
    openStepPlan: (planId) => void w.steps.openPlan(planId),
    openWorkspaceFile: w.ws.openFile,
    selectedTopicId: () => w.topics.activeTopicRef.current?.id ?? null,
    selectedAgentId: () => w.agents.activeAgentIdRef.current,
    showAgent: (id) => {
      w.setSidebarMode("agents");
      w.agents.setActiveAgentId(id);
    },
  };
  const ref = useRef(handle);
  ref.current = handle;
  useEffect(() => workspaceRegistry.register(id, ref), [id]);
  // Every mounted tab is registered; the focused one is the active one, and
  // one on screen in another pane is visible. Shown again, its conversation is
  // read: a reply that finished while the tab was hidden clears its badge, as
  // on a window focus.
  const active = useIsActiveTab();
  const visible = useIsVisibleTab();
  useEffect(() => {
    if (active) workspaceRegistry.activate(id);
  }, [active, id]);
  // Only on coming on screen, and only its own conversation: a focus change
  // between panes already on screen reads nothing again.
  useEffect(() => {
    workspaceRegistry.setVisible(id, visible);
    if (visible && document.visibilityState === "visible") void markRead(ref.current.currentlyViewed());
  }, [visible, id]);
}

// Restores refresh the shared lists; a deletion also drops the selection when
// it was the deleted item.
function archiveHandlers(w: Workspace): ArchiveHandlers {
  const { topics, chats, agents, workflows, steps, live } = w;
  return {
    onTopicRestored: () => void topics.refreshTree(),
    onTopicDeleted: (id) => {
      if (topics.activeTopic?.id === id) topics.setActiveTopic(null);
      void topics.refreshTree();
    },
    onChatRestored: () => chats.reloadChatList(),
    onChatDeleted: (id) => {
      if (chats.activeChat?.id === id) chats.setActiveChat(null);
      chats.reloadChatList();
    },
    onAgentRestored: () => void agents.loadAgents(),
    onAgentDeleted: (id) => {
      if (agents.activeAgentId === id) agents.setActiveAgentId(null);
      void agents.loadAgents();
    },
    onWorkflowsChanged: () => workflows.refreshWorkflows(),
    onStepPlansChanged: (deletedId) => {
      if (deletedId != null && steps.activePlanId === deletedId) void steps.openPlan(null);
      steps.reload();
    },
    onSessionRestored: () => void live.loadMeetingSessions(),
    onSessionDeleted: (id) => {
      if (live.activeSessionId === id) live.setActiveSessionId(null);
      void live.loadMeetingSessions();
    },
  };
}
