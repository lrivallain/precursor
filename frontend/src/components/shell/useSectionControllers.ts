import { useEffect, useRef } from "react";
import { pageTitle } from "../../lib/pageTitle";
import { useAgentsController } from "../../lib/useAgentsController";
import { useChatsController } from "../../lib/useChatsController";
import { useDocumentTitle } from "../../lib/useDocumentTitle";
import { useTabsWaiting } from "../tabs/useTabStatuses";
import { useLiveSessionsController, useLiveSessionsLateEffects } from "../../lib/useLiveSessionsController";
import { usePluginSections } from "../../lib/usePluginSections";
import { useRemindersController } from "../../lib/useRemindersController";
import { useSearchHighlightController } from "../../lib/useSearchHighlightController";
import { useStepPlansController } from "../../lib/useStepPlansController";
import { useTopicsController } from "../../lib/useTopicsController";
import { useWorkflowsController } from "../../lib/useWorkflowsController";
import { useWorkspacesController } from "../../lib/useWorkspacesController";
import type { Workspace, WorkspaceFrame } from "./useWorkspace";
import { changeMode, enterSection } from "./workspaceActions";

type IsViewing = (kind: "topic" | "chat" | "agent", id: number) => boolean;

/**
 * A workspace's section controllers, called in the order their effects must
 * run: after the mount `syncFromUrl` (so no URL effect navigates before it has
 * read the entry URL), live and workspaces ahead of the sections that take
 * their callbacks, chats then topics last among the sections so their event
 * bus handlers keep their place, the `?q=` mirror after every pathname effect.
 */
export function useSectionControllers(frame: WorkspaceFrame, isViewing: IsViewing) {
  const { sidebarMode, atHome, setSidebarMode, setAtHome, closeMobileNav, confirmAction } = frame;
  const { settings, settingsReady, shell } = frame;
  const agentsEnabled = settings?.agents_enabled ?? false;
  const liveEnabled = settings?.live_enabled ?? true;
  // The plugin host and the reminders call back into the workspace's actions,
  // which need every controller: read them from the latest render.
  const selfRef = useRef<Workspace | null>(null);

  const live = useLiveSessionsController({
    sidebarMode,
    atHome,
    setSidebarMode,
    setAtHome,
    closeMobileNav,
    confirmAction,
  });
  const { confirmLeaveRecording } = live;
  const ws = useWorkspacesController({ sidebarMode, setSidebarMode, closeMobileNav });
  const sectionDeps = { sidebarMode, atHome, setSidebarMode, setAtHome, closeMobileNav };
  const agents = useAgentsController({
    ...sectionDeps,
    settingsReady,
    agentsEnabled,
    agentsAvailable: settings?.agents_available ?? false,
    agentsRuntimeStarted: settings?.agents_runtime_started ?? false,
    agentsUnavailableReason: settings?.agents_unavailable_reason ?? null,
    agentsRuntimeError: settings?.agents_runtime_error ?? null,
    isViewing,
    closeWsRoute: ws.closeRoute,
    confirmAction,
    confirmLeaveRecording,
  });
  const steps = useStepPlansController({ ...sectionDeps, closeWsRoute: ws.closeRoute, confirmLeaveRecording });
  const workflows = useWorkflowsController({
    ...sectionDeps,
    settingsReady,
    agentsEnabled,
    closeWsRoute: ws.closeRoute,
    confirmLeaveRecording,
  });
  const chats = useChatsController({ ...sectionDeps, isViewing });
  const topics = useTopicsController({ ...sectionDeps, isViewing });
  const highlight = useSearchHighlightController({
    atHome,
    sidebarMode,
    activeTopic: topics.activeTopic,
    activeChat: chats.activeChat,
    activeAgentId: agents.activeAgentId,
    activeSessionId: live.activeSessionId,
  });

  // A seed only applies to the visit it opened; a later visit starts blank.
  const { setIqSeed } = frame;
  useEffect(() => {
    if (atHome || sidebarMode !== "iq") setIqSeed(null);
  }, [atHome, sidebarMode, setIqSeed]);

  // The live-disabled bounce and the live lazy load, after the `?q=` mirror.
  useLiveSessionsLateEffects(live, { sidebarMode, liveEnabled, setSidebarMode });

  // The plugin section host. Its bounce for a section that went away runs
  // here, after the `?q=` mirror, like the live-disabled one above.
  const plugins = usePluginSections({
    sidebarMode,
    sidebarModeRef: frame.sidebarModeRef,
    settings,
    pluginDescriptors: shell.pluginDescriptors,
    enabledSections: shell.enabledSections,
    setSidebarMode,
    openSettings: shell.openSettings,
    changeMode: (next) => changeMode(selfRef.current!, next),
    handleSelect: topics.handleSelect,
  });

  // Called last so its `reminder.changed` subscription registers after every
  // section's. Its mount load runs in the workspace's early mount effect.
  const reminders = useRemindersController({
    topics,
    chats,
    confirmLeaveRecording,
    enterSection: (next) => enterSection(selfRef.current!, next),
  });

  // After every hook that navigates from an effect (see useDocumentTitle).
  const page = pageTitle({
    atHome,
    mode: sidebarMode,
    topics,
    chats,
    live,
    agents,
    workflows,
    steps,
    workspaces: ws,
    pluginItem: plugins.pageTitle,
  });
  const tabsWaiting = useTabsWaiting();
  const unreadByMode = useDocumentTitle({
    page,
    topicsUnread: topics.topicsUnread,
    chatsUnread: chats.chatsUnread,
    agentsUnread: agents.agentsUnread,
    agentsWaiting: agents.agentsWaiting,
    tabsWaiting,
  });

  const ctls = { live, ws, agents, steps, workflows, chats, topics, highlight, plugins, reminders };
  selfRef.current = { ...frame, ...ctls, unreadByMode, liveEnabled, agentsEnabled, pageTitle: page } as Workspace;
  return { ...ctls, unreadByMode, liveEnabled, agentsEnabled, pageTitle: page };
}

export type SectionControllers = ReturnType<typeof useSectionControllers>;
