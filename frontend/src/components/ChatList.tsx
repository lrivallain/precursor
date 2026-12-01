import { ApprovalBadge } from "./ApprovalBadge";
import { WakeupIcon } from "./WakeupIndicator";
import { useEffect, useMemo, useState } from "react";
import {
  AlarmClock,
  Archive,
  Loader2,
  Mail,
  MailOpen,
  MessageSquare,
  Pencil,
  Pin,
  PinOff,
  Search,
  Settings2,
  Split,
  StickyNote,
} from "lucide-react";
import { api } from "../lib/api";
import { chatListStore } from "../lib/chatListStore";
import { useStoreVersion } from "../lib/externalStore";
import { SectionHeader, useCollapsedSections } from "./CollapsibleSection";
import { InlineTitle } from "./InlineTitle";
import type { Chat } from "../lib/types";
import { useMultiSelect } from "../lib/useMultiSelect";
import { useScrollActiveIntoView } from "../lib/useScrollActiveIntoView";
import { SelectToggleButton, SelectionToolbar, SelectionCheckbox } from "./ListSelection";
import { ContextMenu } from "./ContextMenu";
import { newTabClickProps, openInNewTabItem } from "./tabs/openInNewTab";
import { chatUrl } from "../lib/routes";

const NO_CHATS: Chat[] = [];

interface ChatListProps {
  activeId: number | null;
  streamingIds: number[];
  /** Chat ids with a fired reminder, flagged with an alarm icon. */
  reminderChatIds?: Set<number>;
  onSelect: (chat: Chat) => void;
  /** Open the chat settings drawer (archive/delete/rename/promote live there). */
  onOpenSettings: (chat: Chat) => void;
  onChatsChanged?: () => void;
  /** Bulk-archive the selected chats. Enables multi-select when provided. */
  onArchiveMany?: (ids: number[]) => void | Promise<void>;
  onOpenReminder: (chat: Chat) => void;
  onOpenNotes: (chat: Chat) => void;
}

export function ChatList({
  activeId,
  streamingIds,
  reminderChatIds,
  onSelect,
  onOpenSettings,
  onChatsChanged,
  onArchiveMany,
  onOpenReminder,
  onOpenNotes,
}: ChatListProps) {
  useStoreVersion(chatListStore);
  const chats = chatListStore.list() ?? NO_CHATS;
  const [query, setQuery] = useState("");
  const sel = useMultiSelect();
  const [busy, setBusy] = useState(false);
  const [contextMenu, setContextMenu] = useState<{ chat: Chat; x: number; y: number } | null>(
    null,
  );
  const [renameRequest, setRenameRequest] = useState<{ id: number; token: number } | null>(null);
  const activeItemRef = useScrollActiveIntoView<HTMLDivElement>(activeId);
  const { collapsed: collapsedSections, toggle: toggleSection } = useCollapsedSections(
    "precursor:chats:collapsedSections",
  );

  // The list is shared with the controller (which keeps it current); refetch
  // after a change made here so every reader sees it at once.
  async function refresh(): Promise<void> {
    await chatListStore.load().catch(() => {});
  }

  useEffect(() => {
    void chatListStore.loadShared().catch(() => {});
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return chats;
    return chats.filter((c) => c.title.toLowerCase().includes(q));
  }, [chats, query]);

  const pinned = useMemo(() => filtered.filter((c) => c.pinned), [filtered]);
  const rest = useMemo(() => filtered.filter((c) => !c.pinned), [filtered]);

  const filteredIds = useMemo(() => filtered.map((c) => c.id), [filtered]);
  useEffect(() => {
    if (sel.active) sel.prune(filteredIds);
  }, [filteredIds, sel]);

  const allSelected = filteredIds.length > 0 && filteredIds.every((id) => sel.isSelected(id));

  async function archiveSelected(): Promise<void> {
    if (!onArchiveMany || sel.count === 0) return;
    setBusy(true);
    try {
      await onArchiveMany([...sel.selected]);
      sel.exit();
      await refresh();
      onChatsChanged?.();
    } finally {
      setBusy(false);
    }
  }

  async function renameChat(id: number, title: string): Promise<void> {
    await api.chats.update(id, { title });
    await refresh();
    onChatsChanged?.();
  }

  async function setReadState(chat: Chat): Promise<void> {
    if (chat.unread_count > 0) await api.chats.markRead(chat.id);
    else await api.chats.markUnread(chat.id);
    await refresh();
  }

  async function togglePin(chat: Chat): Promise<void> {
    await api.chats.update(chat.id, { pinned: !chat.pinned });
    await refresh();
    onChatsChanged?.();
  }

  function renderItem(chat: Chat) {
    const isActive = chat.id === activeId;
    const isStreaming = streamingIds.includes(chat.id);
    const selected = sel.isSelected(chat.id);
    return (
      <li key={chat.id}>
        <div
          ref={isActive && !sel.active ? activeItemRef : undefined}
          role="button"
          tabIndex={0}
          {...newTabClickProps(sel.active ? null : chatUrl(chat), () => (sel.active ? sel.toggle(chat.id) : onSelect(chat)))}
          onContextMenu={(event) => {
            if (sel.active) return;
            event.preventDefault();
            setContextMenu({ chat, x: event.clientX, y: event.clientY });
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              if (sel.active) sel.toggle(chat.id);
              else onSelect(chat);
            }
          }}
          className={`group flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer ${
            sel.active && selected
              ? "bg-accent/15"
              : isActive && !sel.active
                ? "section-selected"
                : "hover:bg-surface"
          }`}
        >
          {sel.active ? (
            <SelectionCheckbox checked={selected} />
          ) : isStreaming ? (
            <Loader2 size={14} className="shrink-0 animate-spin text-accent" />
          ) : (
            <MessageSquare size={14} className="shrink-0 opacity-70" />
          )}
          {sel.active ? (
            <span
              className={`flex-1 truncate ${
                chat.unread_count > 0 || reminderChatIds?.has(chat.id) ? "font-semibold" : ""
              }`}
            >
              {chat.title}
            </span>
          ) : (
            <InlineTitle
              title={chat.title}
              onRename={(t) => renameChat(chat.id, t)}
              editRequest={renameRequest?.id === chat.id ? renameRequest.token : 0}
              className={`flex-1 truncate ${
                chat.unread_count > 0 || reminderChatIds?.has(chat.id) ? "font-semibold" : ""
              }`}
            />
          )}
          {chat.parent_topic_title && (
            <span
              className="shrink-0 text-muted"
              aria-label={`Side chat of ${chat.parent_topic_title}`}
              data-tooltip={`Side chat of “${chat.parent_topic_title}”`}
            >
              <Split size={13} />
            </span>
          )}
          {reminderChatIds?.has(chat.id) && (
            <AlarmClock
              size={13}
              className="shrink-0 text-accent"
              aria-label="Reminder waiting"
            />
          )}
          <WakeupIcon kind="chat" id={chat.id} size={13} />
          {(chat.pending_approvals ?? 0) > 0 && (
            <ApprovalBadge count={chat.pending_approvals ?? 0} />
          )}
          {chat.unread_count > 0 && !isActive && (
            <span className="shrink-0 rounded-full bg-accent px-1.5 text-xs text-white">
              {chat.unread_count}
            </span>
          )}
          {!sel.active && (
            <button
              className="hover-reveal hidden shrink-0 rounded p-1 hover:bg-border group-hover:block"
              aria-label="Chat settings"
              data-tooltip="Chat settings"
              onClick={(e) => {
                e.stopPropagation();
                onOpenSettings(chat);
              }}
            >
              <Settings2 size={13} />
            </button>
          )}
        </div>
      </li>
    );
  }

  return (
    <div className="flex flex-1 flex-col overflow-hidden">
      <div className="px-3 py-2 border-b border-border">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search size={14} className="absolute left-2 top-1/2 -translate-y-1/2 text-muted" />
            <input
              type="search"
              placeholder="Search chats..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="w-full rounded border border-border bg-surface py-1.5 pl-7 pr-2 text-sm outline-none focus:border-accent"
            />
          </div>
          {onArchiveMany && !sel.active && filtered.length > 0 && (
            <SelectToggleButton onClick={() => sel.enter()} />
          )}
        </div>
      </div>

      {sel.active && (
        <SelectionToolbar
          count={sel.count}
          allSelected={allSelected}
          onToggleAll={() => sel.toggleAll(filteredIds)}
          onArchive={() => void archiveSelected()}
          onCancel={() => sel.exit()}
          busy={busy}
        />
      )}

      <div className="flex-1 overflow-y-auto p-2">
        {filtered.length === 0 ? (
          <div className="px-2 py-4 text-sm text-muted">No chats yet.</div>
        ) : (
          <>
            {pinned.length > 0 && (
              <div className="mb-2">
                <SectionHeader
                  icon={<Pin size={11} />}
                  label="Pinned"
                  collapsed={collapsedSections.has("pinned")}
                  onToggle={() => toggleSection("pinned")}
                />
                {!collapsedSections.has("pinned") && (
                  <ul className="space-y-0.5">{pinned.map(renderItem)}</ul>
                )}
                <div className="mt-2 border-t border-border" />
              </div>
            )}
            <ul className="space-y-0.5">{rest.map(renderItem)}</ul>
          </>
        )}
      </div>
      {contextMenu && (
        <ContextMenu
          x={contextMenu.x}
          y={contextMenu.y}
          label={`Actions for ${contextMenu.chat.title}`}
          onClose={() => setContextMenu(null)}
          items={[
            openInNewTabItem(chatUrl(contextMenu.chat)),
            {
              label: "Rename",
              icon: Pencil,
              onSelect: () =>
                setRenameRequest({ id: contextMenu.chat.id, token: Date.now() }),
            },
            {
              label: contextMenu.chat.unread_count > 0 ? "Mark as read" : "Mark as unread",
              icon: contextMenu.chat.unread_count > 0 ? MailOpen : Mail,
              onSelect: () => setReadState(contextMenu.chat),
            },
            {
              label: contextMenu.chat.pinned ? "Unpin" : "Pin",
              icon: contextMenu.chat.pinned ? PinOff : Pin,
              onSelect: () => togglePin(contextMenu.chat),
            },
            {
              label: "Set reminder",
              icon: AlarmClock,
              onSelect: () => onOpenReminder(contextMenu.chat),
            },
            {
              label: "New notes",
              icon: StickyNote,
              onSelect: () => onOpenNotes(contextMenu.chat),
            },
            {
              label: "Archive",
              icon: Archive,
              danger: true,
              onSelect: () => archiveSelectedChat(contextMenu.chat.id),
            },
          ]}
        />
      )}
    </div>
  );

  async function archiveSelectedChat(id: number): Promise<void> {
    if (!onArchiveMany) return;
    await onArchiveMany([id]);
    await refresh();
    onChatsChanged?.();
  }
}
