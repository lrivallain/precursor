import { VersionedStore } from "./externalStore";
import type { SidebarMode } from "../components/Sidebar";
import type { AgentSession, Chat, MeetingSession, SearchResult, Topic } from "./types";
import type { OpenWorkspaceFileDetail } from "./workspaceLink";

/**
 * The mounted workspaces (one per tab), which one is active (the focused
 * pane's tab on screen) and which others are visible (on screen in another
 * pane). App-wide code (read sync, the command palette, global shortcuts,
 * app-level window events) reaches a workspace only through here, so it acts on
 * the active one and never on a hidden one; read state also follows the
 * visible ones.
 */

export type ViewedConversation = { kind: "topic" | "chat" | "agent"; id: number } | null;

/** What the archive panel reports, applied to the active workspace's selection. */
export interface ArchiveHandlers {
  onTopicRestored: (topic: Topic) => void;
  onTopicDeleted: (topicId: number) => void;
  onChatRestored: (chat: Chat) => void;
  onChatDeleted: (chatId: number) => void;
  onAgentRestored: (agent: AgentSession) => void;
  onAgentDeleted: (agentId: number) => void;
  onSessionRestored: (session: MeetingSession) => void;
  onSessionDeleted: (sessionId: number) => void;
  onWorkflowsChanged: () => void;
  onStepPlansChanged: (deletedPlanId?: number) => void;
}

/** The actions a workspace offers the app shell. */
export interface WorkspaceHandle {
  /** The conversation on screen, if any: its kind matches the mode and it is selected. */
  currentlyViewed: () => ViewedConversation;
  /** A topic or chat turn finished streaming. */
  streamComplete: (kind: "topic" | "chat", id: number) => Promise<void>;
  changeMode: (mode: SidebarMode) => Promise<void>;
  goHome: () => Promise<void>;
  openSearchResult: (result: SearchResult, query: string) => Promise<void>;
  /** The "n" shortcut. */
  newFromShortcut: () => void;
  /** ⌘⇧K: open IQ seeded with `question`. */
  askIQ: (question: string) => void;
  openAgent: (id: number) => void;
  newStepPlan: () => void;
  /** The palette's starting query: the search being highlighted, if any. */
  paletteQuery: () => string;
  collectionsChanged: () => void;
  archive: ArchiveHandlers;
  /** `OPEN_TOPIC_EVENT`. */
  openTopic: (topicId: number) => void;
  /** `OPEN_CHAT_EVENT`. */
  openChat: (chat: Chat) => void;
  /** `precursor:open-agent`: a null id opens the new-agent form. */
  openAgentEvent: (detail: { id: number | null; topicId?: number }) => void;
  /** `precursor:message-jump`. */
  messageJump: () => void;
  /** `OPEN_STEP_PLAN_EVENT`. */
  openStepPlan: (planId: number) => void;
  /** `OPEN_WORKSPACE_FILE_EVENT`. */
  openWorkspaceFile: (detail: OpenWorkspaceFileDetail) => void;
  /** The selected topic and agent, whatever section is on screen (notifications skip them). */
  selectedTopicId: () => number | null;
  selectedAgentId: () => number | null;
  /** An agent's approval notification was clicked. */
  showAgent: (id: number) => void;
}

/**
 * Registered workspaces by id. A registration hands over a ref so calls always
 * reach the workspace's latest render. The first workspace registered becomes
 * active; unregistering the active one leaves none active.
 */
export class WorkspaceRegistry<H> extends VersionedStore {
  private readonly handles = new Map<string, { readonly current: H }>();
  private activeKey: string | null = null;
  /** The workspaces on screen in a pane beside the active one (split view). */
  private readonly visibleKeys = new Set<string>();

  register(id: string, handle: { readonly current: H }): () => void {
    this.handles.set(id, handle);
    if (this.activeKey == null) this.activeKey = id;
    this.notify();
    return () => {
      if (this.handles.get(id) !== handle) return;
      this.handles.delete(id);
      this.visibleKeys.delete(id);
      if (this.activeKey === id) this.activeKey = null;
      this.notify();
    };
  }

  /** Make a registered workspace the active one; an unknown id is ignored. */
  activate(id: string): void {
    if (!this.handles.has(id) || this.activeKey === id) return;
    this.activeKey = id;
    this.notify();
  }

  /** Whether a workspace is on screen (the active one always is). */
  setVisible(id: string, visible: boolean): void {
    if (visible) this.visibleKeys.add(id);
    else this.visibleKeys.delete(id);
  }

  // The keys on screen: the active one first, then the other visible panes'.
  private visibleOrder(): string[] {
    const keys = [this.activeKey, ...[...this.visibleKeys].filter((k) => k !== this.activeKey)];
    return keys.filter((k): k is string => k != null && this.handles.has(k));
  }

  /** The workspaces on screen: the active one first, then the other visible panes'. */
  visible(): H[] {
    return this.visibleOrder().map((k) => this.handles.get(k)!.current);
  }

  /**
   * Whether `id` is the one workspace that acts for whatever `matches` (a
   * conversation shown twice, side by side): the first on screen that matches,
   * the active one first. True when none on screen matches, so a workspace
   * not registered yet still acts.
   */
  isReader(id: string, matches: (handle: H) => boolean): boolean {
    const reader = this.visibleOrder().find((k) => matches(this.handles.get(k)!.current));
    return reader == null || reader === id;
  }

  /** Whether any workspace on screen matches `fn`. */
  someVisible(fn: (handle: H) => boolean): boolean {
    return this.visible().some(fn);
  }

  activeId(): string | null {
    return this.activeKey;
  }

  active(): H | null {
    return this.activeKey == null ? null : (this.handles.get(this.activeKey)?.current ?? null);
  }

  /** Run `fn` on the active workspace; a no-op returning undefined when there is none. */
  dispatch<R>(fn: (handle: H) => R): R | undefined {
    const handle = this.active();
    return handle == null ? undefined : fn(handle);
  }
}

export const workspaceRegistry = new WorkspaceRegistry<WorkspaceHandle>();
