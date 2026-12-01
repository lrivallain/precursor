import { useState } from "react";
import {
  AlarmClock,
  Archive,
  ChevronDown,
  ChevronRight,
  Clock,
  Layers,
  Mail,
  MailOpen,
  MessageSquarePlus,
  Pencil,
  Pin,
  PinOff,
  Plus,
  StickyNote,
} from "lucide-react";
import { collectionColor } from "../../lib/collections";
import { startSideChat } from "../../lib/sideChats";
import type { Collection, TopicNode } from "../../lib/types";
import { ApprovalBadge } from "../ApprovalBadge";
import { ContextMenu, type ContextMenuItem } from "../ContextMenu";
import { InlineTitle } from "../InlineTitle";
import { WakeupIcon } from "../WakeupIndicator";
import { newTabClickProps, openInNewTabItem } from "../tabs/openInNewTab";

/** What a topic row can do, shared by the tree and the pinned list. */
export interface TopicRowActions {
  onSelect: (id: number) => void;
  onRename: (id: number, title: string) => void | Promise<void>;
  onSetRead: (id: number, unread: boolean) => void | Promise<void>;
  onTogglePin: (id: number, pinned: boolean) => void | Promise<void>;
  onArchive: (id: number) => void | Promise<void>;
  onOpenReminder: (id: number) => void;
  onOpenNotes: (id: number) => void;
  collections?: Collection[];
  onMoveToCollection?: (topicId: number, collectionId: number) => void | Promise<void>;
  /** The topic's URL, for ⌘-click, middle click and "Open in new tab". */
  urlOf: (node: TopicNode) => string;
}

/** Where the rows stand: the selection and what streams. */
export interface TopicRowState {
  activeId: number | null;
  /** Callback ref attached to the active row so it can be scrolled into view. */
  activeItemRef: (el: HTMLDivElement | null) => void;
  streamingTopicIds: number[];
  reminderTopicIds?: Set<number>;
}

// Starts a side chat on the whole topic and leaves for it (see lib/sideChats).
function openSideChat(topicId: number): void {
  void startSideChat(topicId).catch(() => {
    // the topic may have gone since the menu opened; stay put
  });
}

export function StreamingDots() {
  return (
    <span className="inline-flex gap-0.5 items-center px-1" aria-label="Assistant is responding">
      <span className="w-1 h-1 rounded-full bg-blue-500 animate-bounce [animation-delay:-0.3s]" />
      <span className="w-1 h-1 rounded-full bg-blue-500 animate-bounce [animation-delay:-0.15s]" />
      <span className="w-1 h-1 rounded-full bg-blue-500 animate-bounce" />
    </span>
  );
}

export function UnreadBadge({ count }: { count: number }) {
  return (
    <span
      className="inline-flex items-center justify-center min-w-[16px] h-[16px] px-1 text-[10px] font-medium rounded-full bg-blue-500 text-white"
      aria-label={`${count} unread ${count === 1 ? "message" : "messages"}`}
    >
      {count > 9 ? "9+" : count}
    </span>
  );
}

/**
 * Builds the "Move to collection" submenu, omitting the topic's current
 * collection. Moving a topic carries its whole subtree along.
 */
function moveToCollectionItems(node: TopicNode, actions: TopicRowActions): ContextMenuItem[] {
  const { collections, onMoveToCollection: onMove } = actions;
  if (!onMove || !collections || collections.length < 2) return [];
  const targets = collections.filter((c) => c.id !== node.collection_id);
  if (targets.length === 0) return [];
  return [
    {
      label: "Move to collection",
      icon: Layers,
      submenu: targets.map((c) => ({
        label: c.name,
        dot: collectionColor(c.accent).dot,
        onSelect: () => onMove(node.id, c.id),
      })),
    },
  ];
}

function topicMenuItems(node: TopicNode, actions: TopicRowActions, rename: () => void): ContextMenuItem[] {
  return [
    openInNewTabItem(actions.urlOf(node)),
    { label: "Rename", icon: Pencil, onSelect: rename },
    {
      label: node.unread_count > 0 ? "Mark as read" : "Mark as unread",
      icon: node.unread_count > 0 ? MailOpen : Mail,
      onSelect: () => actions.onSetRead(node.id, node.unread_count === 0),
    },
    {
      label: node.pinned ? "Unpin" : "Pin",
      icon: node.pinned ? PinOff : Pin,
      onSelect: () => actions.onTogglePin(node.id, !node.pinned),
    },
    { label: "Set reminder", icon: AlarmClock, onSelect: () => actions.onOpenReminder(node.id) },
    { label: "New notes", icon: StickyNote, onSelect: () => actions.onOpenNotes(node.id) },
    { label: "New side chat", icon: MessageSquarePlus, onSelect: () => openSideChat(node.id) },
    ...moveToCollectionItems(node, actions),
    { label: "Archive", icon: Archive, danger: true, onSelect: () => actions.onArchive(node.id) },
  ];
}

/** A topic row's right-click menu and its rename request, shared by both row kinds. */
function useTopicMenu(node: TopicNode, actions: TopicRowActions) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const [renameRequest, setRenameRequest] = useState(0);
  const onContextMenu = (event: React.MouseEvent) => {
    event.preventDefault();
    setAt({ x: event.clientX, y: event.clientY });
  };
  const menu = at && (
    <ContextMenu
      x={at.x}
      y={at.y}
      label={`Actions for ${node.title}`}
      onClose={() => setAt(null)}
      items={topicMenuItems(node, actions, () => setRenameRequest(Date.now()))}
    />
  );
  return { onContextMenu, menu, renameRequest };
}

// The row's state badge: streaming, a failed schedule, approvals, or unread.
function TopicStatus({ node, streaming }: { node: TopicNode; streaming: boolean }) {
  if (streaming) return <StreamingDots />;
  if (node.schedule != null && node.schedule.status === "error") {
    return (
      <span
        className="w-2 h-2 rounded-full bg-red-500 shrink-0"
        aria-label="Last run failed"
        data-tooltip="Last run failed"
      />
    );
  }
  if ((node.pending_approvals ?? 0) > 0) return <ApprovalBadge count={node.pending_approvals ?? 0} />;
  return node.unread_count > 0 ? <UnreadBadge count={node.unread_count} /> : null;
}

function ScheduleIcon({ node }: { node: TopicNode }) {
  if (node.schedule == null) return null;
  const paused = node.schedule.enabled === false;
  return (
    <Clock
      size={11}
      className={`shrink-0 ${paused ? "text-muted/50" : "text-muted"}`}
      aria-label={paused ? "Schedule paused" : "Scheduled"}
      data-tooltip={paused ? "Schedule paused" : "Runs on a schedule"}
    />
  );
}

function ReminderIcon() {
  return <AlarmClock size={12} className="text-accent shrink-0" aria-label="Reminder waiting" />;
}

function ExpandToggle({ hasChildren, open, onToggle }: { hasChildren: boolean; open: boolean; onToggle: () => void }) {
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <button
      className="p-0.5 text-muted disabled:opacity-30"
      disabled={!hasChildren}
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
      onAuxClick={(e) => e.stopPropagation()}
      aria-label={open ? "Collapse" : "Expand"}
      data-tooltip={hasChildren ? (open ? "Collapse" : "Expand") : undefined}
    >
      {hasChildren ? <Icon size={14} /> : <span className="inline-block w-3.5" />}
    </button>
  );
}

// Unread rows and rows with a waiting reminder read bold, unless they stream.
function boldTitle(node: TopicNode, hasReminder: boolean, streaming: boolean): string {
  return (node.unread_count > 0 || hasReminder) && !streaming ? "font-semibold" : "";
}

interface TopicItemProps {
  node: TopicNode;
  depth: number;
  state: TopicRowState;
  actions: TopicRowActions;
  collapsedIds: ReadonlySet<number>;
  onToggleCollapsed: (id: number) => void;
  onCreate: (parentId: number | null) => void;
}

export function TopicItem({ node, depth, state, actions, collapsedIds, onToggleCollapsed, onCreate }: TopicItemProps) {
  const open = !collapsedIds.has(node.id);
  const isActive = node.id === state.activeId;
  const isStreaming = state.streamingTopicIds.includes(node.id);
  const hasChildren = node.children.length > 0;
  const hasReminder = state.reminderTopicIds?.has(node.id) ?? false;
  const scheduleDisabled = node.schedule?.enabled === false;
  const { onContextMenu, menu, renameRequest } = useTopicMenu(node, actions);

  return (
    <li>
      <div
        ref={isActive ? state.activeItemRef : undefined}
        className={`group flex items-center gap-1 px-1.5 py-1 rounded cursor-pointer text-sm ${
          isActive ? "section-selected" : "hover:bg-surface text-text/90"
        }`}
        style={{ paddingLeft: 6 + depth * 12 }}
        {...newTabClickProps(actions.urlOf(node), () => actions.onSelect(node.id))}
        onContextMenu={onContextMenu}
      >
        <ExpandToggle hasChildren={hasChildren} open={open} onToggle={() => onToggleCollapsed(node.id)} />
        <InlineTitle
          title={node.title}
          onRename={(t) => actions.onRename(node.id, t)}
          editRequest={renameRequest}
          className={`flex-1 truncate ${boldTitle(node, hasReminder, isStreaming)} ${scheduleDisabled ? "text-muted" : ""}`}
        />
        <ScheduleIcon node={node} />
        {node.pinned && <Pin size={11} className="text-muted shrink-0" aria-label="Pinned" />}
        <WakeupIcon kind="topic" id={node.id} />
        {hasReminder && <ReminderIcon />}
        <TopicStatus node={node} streaming={isStreaming} />
        {node.github_issue_number && (
          <span className="text-[10px] text-muted">#{node.github_issue_number}</span>
        )}
        <button
          className="hover-reveal p-0.5 opacity-0 group-hover:opacity-100 text-muted hover:text-text"
          onClick={(e) => {
            e.stopPropagation();
            onCreate(node.id);
          }}
          // A middle click on the button is not one on the row (no background tab).
          onAuxClick={(e) => e.stopPropagation()}
          aria-label="Add child topic"
          data-tooltip="Add child topic"
        >
          <Plus size={12} />
        </button>
      </div>
      {menu}
      {hasChildren && open && (
        <ul className="space-y-0.5">
          {node.children.map((child) => (
            <TopicItem
              key={child.id}
              node={child}
              depth={depth + 1}
              state={state}
              actions={actions}
              collapsedIds={collapsedIds}
              onToggleCollapsed={onToggleCollapsed}
              onCreate={onCreate}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export function PinnedItem({ node, state, actions }: { node: TopicNode; state: TopicRowState; actions: TopicRowActions }) {
  const isActive = node.id === state.activeId;
  const isStreaming = state.streamingTopicIds.includes(node.id);
  const hasReminder = state.reminderTopicIds?.has(node.id) ?? false;
  const { onContextMenu, menu, renameRequest } = useTopicMenu(node, actions);
  return (
    <li>
      <div
        ref={isActive ? state.activeItemRef : undefined}
        className={`flex items-center gap-1.5 px-2 py-1 rounded cursor-pointer text-sm ${
          isActive ? "section-selected" : "hover:bg-surface text-text/90"
        }`}
        {...newTabClickProps(actions.urlOf(node), () => actions.onSelect(node.id))}
        onContextMenu={onContextMenu}
      >
        <Pin size={12} className="text-muted shrink-0" />
        <InlineTitle
          title={node.title}
          onRename={(t) => actions.onRename(node.id, t)}
          editRequest={renameRequest}
          className={`flex-1 truncate ${boldTitle(node, hasReminder, isStreaming)}`}
        />
        {hasReminder && <ReminderIcon />}
        <WakeupIcon kind="topic" id={node.id} />
        <TopicStatus node={{ ...node, schedule: null }} streaming={isStreaming} />
      </div>
      {menu}
    </li>
  );
}
