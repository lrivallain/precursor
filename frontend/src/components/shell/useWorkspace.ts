import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, RefObject, SetStateAction } from "react";
import type { SidebarMode } from "../Sidebar";
import type { IQSeed } from "../IQMain";
import { useConfirm } from "../ConfirmDialog";
import { isHomePath, isPluginMode, parseAppRoute } from "../../lib/routes";
import { useSettings, useSettingsReady } from "../../lib/settingsStore";
import { useStreamVersion } from "../../lib/streamStore";
import { useKeepAliveEffect } from "../../lib/useKeepAliveEffect";
import { useDrawerEscape } from "../../lib/useGlobalShortcuts";
import { useIsNarrow } from "../../lib/useMediaQuery";
import { useMobileNav } from "../../lib/useMobileNav";
import { locHref } from "../../lib/routeSource";
import { useRouteSource } from "../../lib/useRoute";
import type { ViewedConversation } from "../../lib/workspaceRegistry";
import { useShell } from "./shellContext";
import { useSectionControllers, type SectionControllers } from "./useSectionControllers";

/**
 * One workspace's view state: its section and home flag, its layout (sidebar,
 * mobile drawer), the IQ seed and its section controllers. The URL of its
 * route source owns mode + selection, so a deep link starts it in that mode.
 */
export function useWorkspace() {
  const frame = useWorkspaceFrame();
  const ctlRef = useRef<SectionControllers | null>(null);
  const currentlyViewed = useCallback(
    (): ViewedConversation => viewedIn(frame.sidebarModeRef.current, ctlRef.current),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const isViewing = useCallback(
    (kind: "topic" | "chat" | "agent", id: number): boolean => {
      const v = currentlyViewed();
      return v != null && v.kind === kind && v.id === id;
    },
    [currentlyViewed],
  );
  useUrlSync(frame, ctlRef);
  const ctls = useSectionControllers(frame, isViewing);
  ctlRef.current = ctls;
  return { ...frame, ...ctls, currentlyViewed };
}

export type Workspace = ReturnType<typeof useWorkspace>;

export type WorkspaceFrame = ReturnType<typeof useWorkspaceFrame>;

// Single source of truth for "which conversation is actually on screen right
// now". A conversation is only being viewed when its type matches the current
// sidebar mode AND it's the active item: the active refs persist across mode
// switches, so checking the id alone would treat a conversation the user left
// (e.g. a still-streaming topic they navigated away from) as "viewed" and
// wrongly mark it read when its turn finishes. Every auto-mark-read decision
// funnels through this so read state stays reliable.
function viewedIn(mode: SidebarMode, ctls: SectionControllers | null): ViewedConversation {
  if (!ctls) return null;
  if (mode === "topics" && ctls.topics.activeTopicRef.current) {
    return { kind: "topic", id: ctls.topics.activeTopicRef.current.id };
  }
  if (mode === "chats" && ctls.chats.activeChatRef.current) {
    return { kind: "chat", id: ctls.chats.activeChatRef.current.id };
  }
  if (mode === "agents" && ctls.agents.activeAgentIdRef.current != null) {
    return { kind: "agent", id: ctls.agents.activeAgentIdRef.current };
  }
  return null;
}

function useWorkspaceFrame() {
  const route = useRouteSource();
  const shell = useShell();
  const [sidebarMode, setSidebarMode] = useState<SidebarMode>(() => parseAppRoute(route.location()).mode);
  // The root path `/` shows the home launcher instead of any mode's content.
  const [atHome, setAtHome] = useState<boolean>(() => isHomePath(route.location()));
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  // Phone-sized viewports can't afford a permanent sidebar column, so the whole
  // navigation surface moves into an off-canvas drawer that overlays the main
  // pane. `narrow` drives every layout branch that differs.
  const narrow = useIsNarrow();
  const mobileNav = useMobileNav(narrow);
  // What ⌘⇧K hands the IQ section: the selected text, and a counter so a
  // repeat press while already there still refocuses the question box.
  const [iqSeed, setIqSeed] = useState<IQSeed | null>(null);
  useDrawerEscape(mobileNav.mobileNavOpen, mobileNav.setMobileNavOpen);
  useStreamVersion();
  const settings = useSettings();
  const settingsReady = useSettingsReady();
  const { enabledSections } = shell;
  const activeSection = useMemo(
    () => enabledSections.find((sec) => sec.id === sidebarMode) ?? null,
    [enabledSections, sidebarMode],
  );
  const confirmAction = useConfirm();
  // Mirror the current sidebar mode into a ref. The active item refs persist
  // across mode switches (changeMode doesn't clear them), so "the user is
  // actually looking at this conversation" means its ref matches AND its mode is
  // on screen. The (registered-once) event handlers read this to avoid marking a
  // conversation read when a background update lands in a mode the user left.
  const sidebarModeRef = useRef<SidebarMode>(sidebarMode);
  useEffect(() => {
    sidebarModeRef.current = sidebarMode;
  }, [sidebarMode]);
  return {
    route,
    shell,
    sidebarMode,
    setSidebarMode: setSidebarMode as Dispatch<SetStateAction<SidebarMode>>,
    sidebarModeRef,
    atHome,
    setAtHome,
    sidebarCollapsed,
    setSidebarCollapsed,
    narrow,
    ...mobileNav,
    iqSeed,
    setIqSeed,
    settings,
    settingsReady,
    activeSection,
    confirmAction,
  };
}

// The mount loads and the path-based routing. The URL path is the single
// source of truth for mode + selection (the full scheme, parsers and builders
// live in lib/routes.ts). `syncFromUrl` runs on mount + back/forward; the
// section controllers' effects push the URL when the active item changes.
// Equality checks break the feedback loop. Both effects run before the section
// controllers' effects and read the controllers of the render they follow.
function useUrlSync(frame: WorkspaceFrame, ctlRef: RefObject<SectionControllers | null>): void {
  const { route, setAtHome, setSidebarMode, closeMobileNav } = frame;

  // The topics loads run here rather than in the topics controller: this runs
  // before the mount `syncFromUrl`, so the tree and collections requests go out
  // ahead of any topic URL it resolves. That order decides whether a deep link
  // that fails to resolve stays in the address bar, since the controller's
  // "nothing selected" URL effect waits on the collections and on the pending
  // resolution. The reminders load goes first.
  // Once per workspace: a tab shown again keeps its state (see useKeepAliveEffect).
  useKeepAliveEffect(() => {
    const c = ctlRef.current!;
    void c.reminders.loadReminders();
    void c.topics.refreshTree();
    void c.topics.refreshCollections();
    c.chats.reloadChatList();
  }, []);

  // The initial sync runs once. A tab shown again re-syncs only if its route
  // moved while it was hidden (a link opened into it); otherwise it just
  // re-attaches Back/Forward, so an open editor or composer survives.
  const seenHref = useRef<string | null>(null);
  useEffect(() => {
    const c = ctlRef.current!;
    const href = () => locHref(route.location());
    const syncFromUrl = (): void => {
      seenHref.current = href();
      c.agents.setAgentComposerOpen(false);
      c.workflows.setWorkflowEditor(null);
      closeMobileNav();
      c.highlight.syncFromUrl();
      if (isHomePath(route.location())) {
        setAtHome(true);
        c.ws.closeRoute();
        return;
      }
      setAtHome(false);
      const r = parseAppRoute(route.location());
      setSidebarMode(r.mode);
      if (r.mode === "workspaces") {
        c.ws.syncFromRoute();
        return;
      }
      // Left workspaces: clear its route state so a stale slug/path can't leak.
      c.ws.closeRoute();
      syncSection(c, r);
    };
    if (seenHref.current !== href()) syncFromUrl();
    const offPop = route.onPop(syncFromUrl);
    // The workspace's own writes, seen while it is on screen.
    const offChange = route.subscribe(() => {
      seenHref.current = href();
    });
    return () => {
      offPop();
      offChange();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route]);
}

// Hand the parsed route to the section that owns it.
function syncSection(c: SectionControllers, r: ReturnType<typeof parseAppRoute>): void {
  // A plugin section owns everything under its root; hand it the fresh
  // segments/hash and let it reconcile (initial load + back/forward).
  if (isPluginMode(r.mode)) c.plugins.syncFromRoute(r);
  else if (r.mode === "live") c.live.syncFromRoute(r);
  else if (r.mode === "workflows") c.workflows.syncFromRoute(r);
  else if (r.mode === "steps") c.steps.syncFromRoute(r);
  else if (r.mode === "agents") c.agents.syncFromRoute(r);
  else if (r.mode === "topics") c.topics.syncFromRoute(r);
  else if (r.mode !== "iq") c.chats.syncFromRoute(r);
}
