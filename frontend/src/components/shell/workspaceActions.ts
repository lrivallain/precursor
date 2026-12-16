import type { SidebarMode } from "../Sidebar";
import { api } from "../../lib/api";
import { type DockAction, runQuickAction } from "../../lib/quickActions";
import { overlayHost } from "../../lib/overlayHost";
import { isPluginMode, parseAppRoute } from "../../lib/routes";
import type { SearchResult } from "../../lib/types";
import type { Workspace } from "./useWorkspace";

/**
 * A workspace's navigation actions, as functions of its current render. Bind
 * them per render with `bindActions` so each call sees that render's state.
 */

// Section navigation always opens the Agents/Workflows overview. Item links
// use their own handlers so this policy never discards a deep-link target.
export async function changeMode(w: Workspace, next: SidebarMode): Promise<void> {
  const overview = next === "agents" || next === "workflows" || next === "steps";
  // Clicking the active mode's tab while on the home launcher still needs to
  // leave home, so only short-circuit when we're already showing that mode.
  if (next === w.sidebarMode && !w.atHome && !overview) return;
  if (!(await w.live.confirmLeaveRecording())) return;
  w.setAtHome(false);
  const target = enterSectionUrl(w, next);
  if (w.route.location().pathname !== target) w.route.navigate(target);
  if (next === "workspaces") w.ws.syncFromRoute();
  else w.ws.closeRoute();
  w.setSidebarMode(next);
  // These section buttons explicitly select the overview, like a list item.
  if (overview) w.closeMobileNav();
}

// The URL a section opens on, resetting the sections that open on an overview.
function enterSectionUrl(w: Workspace, next: SidebarMode): string {
  if (next === "topics") return w.topics.sectionUrl();
  if (next === "chats") return w.chats.sectionUrl();
  if (next === "live") {
    w.live.enterOverview();
    return "/live";
  }
  if (next === "agents") {
    w.agents.enterOverview();
    return "/agents";
  }
  if (next === "workflows") {
    w.workflows.enterOverview();
    return "/workflows";
  }
  if (next === "steps") {
    w.steps.enterOverview();
    return "/steps";
  }
  if (next === "iq") return "/iq";
  // Re-entering a plugin section restores the sub-route it was left at.
  if (isPluginMode(next)) return w.plugins.sectionUrl(next);
  return "/ws";
}

// ⌘⇧K: jump to the IQ section, seeding the question with the selection.
async function askIQ(w: Workspace, question: string): Promise<void> {
  w.setIqSeed((prev) => ({ question, nonce: (prev?.nonce ?? 0) + 1 }));
  await changeMode(w, "iq");
}

// Enter Topics or Chats to show a conversation the caller has already fetched
// and selects in the same batch, e.g. a fired reminder's. Unlike changeMode it
// doesn't navigate: that section's URL effect pushes the one entry.
export function enterSection(w: Workspace, next: "topics" | "chats"): void {
  w.closeMobileNav();
  w.setAtHome(false);
  w.ws.closeRoute();
  w.setSidebarMode(next);
}

// Navigate to the root home launcher.
async function goHome(w: Workspace): Promise<void> {
  if (!(await w.live.confirmLeaveRecording())) return;
  w.closeMobileNav();
  if (w.route.location().pathname !== "/") w.route.navigate("/");
  w.ws.closeRoute();
  w.setAtHome(true);
}

// The sidebar "+" (mode-aware) leaves the home launcher and drops into a
// mode's start surface. The home cards themselves stay on `/` and reveal the
// start surface inline.
function startNewFromHome(w: Workspace, mode: SidebarMode): void {
  w.setAtHome(false);
  w.ws.closeRoute();
  const section = overviewSection(w, mode);
  if (mode === "topics") {
    w.topics.startNew();
    w.route.navigate(w.topics.modeUrl());
  } else if (mode === "chats") {
    w.chats.startNew();
  } else if (section) {
    section.startNew();
    w.route.navigate(`/${mode}`);
  } else {
    w.route.navigate("/ws");
    w.setSidebarMode("workspaces");
    w.ws.syncFromRoute();
    w.ws.startNew();
    return;
  }
  w.setSidebarMode(mode);
}

// The sections whose "new" opens a start surface on their own root URL.
function overviewSection(w: Workspace, mode: SidebarMode): { startNew: () => void } | null {
  switch (mode) {
    case "live":
      return w.live;
    case "agents":
      return w.agents;
    case "workflows":
      return w.workflows;
    case "steps":
      return w.steps;
    default:
      return null;
  }
}

// The "n" shortcut: the "+" button's action, only where that button exists.
// The home launcher has no current section, so it stays out.
function newFromShortcut(w: Workspace): void {
  if (w.atHome || w.sidebarMode === "iq") return;
  if (isPluginMode(w.sidebarMode) && !w.activeSection?.onNew) return;
  handleNew(w);
}

// The sidebar header's single "New" button adapts to the active mode so the
// create affordance lives in the same place across sections. Chats and agents
// drop the selection to reveal their "start" landing surface; topics open the
// create dialog directly.
function handleNew(w: Workspace): void {
  w.closeMobileNav();
  // The "+" always lands on a mode's create surface, so leave the home
  // launcher (routing to the current mode's start surface) if we're on it.
  if (w.atHome) {
    startNewFromHome(w, w.sidebarMode);
    return;
  }
  const mode = w.sidebarMode;
  const section = overviewSection(w, mode);
  if (mode === "topics") w.topics.handleCreate(null);
  else if (mode === "chats") w.chats.startNew();
  else if (section) section.startNew();
  // Core owns the button; the section owns what it means. A section with no
  // `onNew` has no "+" either (see `supportsNew` in Sidebar).
  else if (isPluginMode(mode)) w.activeSection?.onNew?.(w.plugins.sectionHost);
  else w.ws.startNew();
}

// Open a content-search hit (command palette, IQ). Mirrors the per-section
// deep-link resolution: leave home, switch mode, and reveal the entity by its
// stable id (topic/chat/live-session row id, or agent internal id).
async function openSearchResult(w: Workspace, result: SearchResult, query: string): Promise<void> {
  if (!(await w.live.confirmLeaveRecording())) return;
  // Resolve the hit first, then leave home, switch mode and select it in one
  // batch. A commit in between would show the section's previous selection,
  // and a URL effect would push an entry for it (or, with nothing selected,
  // replace the entry being left), so Back wouldn't return here.
  const reveal = (mode: SidebarMode): void => {
    w.setAtHome(false);
    w.highlight.openForSearch(`${result.section}:${result.entity_id}`, query.trim());
    w.setSidebarMode(mode);
  };
  try {
    if (result.section === "topics") {
      const topic = await api.topics.get(result.entity_id);
      reveal("topics");
      w.closeMobileNav();
      await w.topics.selectTopic(topic);
    } else if (result.section === "chats") {
      const chat = await api.chats.get(result.entity_id);
      reveal("chats");
      await w.chats.handleSelectChat(chat);
    } else if (result.section === "agents") {
      reveal("agents");
      w.agents.setActiveAgentId(result.entity_id);
    } else if (result.section === "live") {
      const session = await w.live.resolveSearchHit(result.entity_id);
      if (!session) return;
      reveal("live");
      w.live.setActiveSessionId(session.id);
    }
  } catch {
    // Entity may have been deleted since the search: stay where we are
    // rather than surfacing an error.
  }
}

// Each composer owns its own role pill; this is the shared persistence path
// they and the `/role` command funnel through. Selecting the default role
// persists null (which resolves to default server-side). Live sessions are
// absent on purpose: LiveView persists its own role from its capture toolbar,
// the way it already does for the meeting language.
async function setRoleForActive(w: Workspace, roleName: string | null): Promise<void> {
  if (w.sidebarMode === "topics" && w.topics.activeTopic) {
    await w.topics.setRoleForActive(roleName);
  } else if (w.sidebarMode === "chats" && w.chats.activeChat) {
    await w.chats.setRoleForActive(roleName);
  } else if (w.sidebarMode === "agents" && w.agents.activeAgent) {
    const updated = await api.agents.update(w.agents.activeAgent.id, { role: roleName });
    w.agents.setAgents((prev) => (prev ? prev.map((a) => (a.id === updated.id ? updated : a)) : prev));
  }
}

// A tile of the floating quick actions: core's start their section's create
// flow, a plugin's runs its own action with the host an overlay gets (the
// section from the route, as the overlay reads it: not `sidebarMode`, which
// keeps the last section while the home launcher shows).
async function dockAction(w: Workspace, action: DockAction): Promise<void> {
  if (action.kind === "plugin") {
    w.closeMobileNav();
    runQuickAction(action.plugin, overlayHost(parseAppRoute(w.route.location()).mode));
    return;
  }
  if (!(await w.live.confirmLeaveRecording())) return;
  w.closeMobileNav();
  startNewFromHome(w, action.section);
}

export function bindActions(w: Workspace) {
  return {
    changeMode: (next: SidebarMode) => changeMode(w, next),
    askIQ: (question: string) => askIQ(w, question),
    goHome: () => goHome(w),
    startNewFromHome: (mode: SidebarMode) => startNewFromHome(w, mode),
    dockAction: (action: DockAction) => dockAction(w, action),
    newFromShortcut: () => newFromShortcut(w),
    handleNew: () => handleNew(w),
    openSearchResult: (result: SearchResult, query: string) => openSearchResult(w, result, query),
    setRoleForActive: (roleName: string | null) => setRoleForActive(w, roleName),
  };
}

export type WorkspaceActions = ReturnType<typeof bindActions>;
