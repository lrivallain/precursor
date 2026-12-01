import { useEffect, useRef, useState } from "react";
import type { Dispatch, RefObject, SetStateAction } from "react";
import type { SidebarMode } from "../components/Sidebar";
import { api } from "./api";
import { chatListStore } from "./chatListStore";
import { eventBus } from "./events";
import { useStoreVersion } from "./externalStore";
import { openNotes } from "./notesOpen";
import { chatUrl, type AppRoute } from "./routes";
import { useRouteSource } from "./useRoute";
import { convKey, streamStore } from "./streamStore";
import { useTranscriptReload } from "./useTranscriptReload";
import { holdView, isViewHeld } from "./viewHolds";
import type { Attachment, Chat } from "./types";
import { windowFocused } from "./windowFocus";

// Shell state the chats section reads or drives. The once-registered listeners
// (App's `syncFromUrl`, stream completion and focus handler, the event bus
// below) keep the first render's controller, so everything they call only
// touches refs, state setters and the stable `isViewing`.
export interface ChatsControllerDeps {
  sidebarMode: SidebarMode;
  atHome: boolean;
  isViewing: (kind: "topic" | "chat" | "agent", id: number) => boolean;
  setSidebarMode: Dispatch<SetStateAction<SidebarMode>>;
  setAtHome: Dispatch<SetStateAction<boolean>>;
  closeMobileNav: () => void;
}

/** What the start composer hands over beyond the typed prompt. */
export interface StartChatOptions {
  /** A chat already created to hold the uploads; reused instead of making one. */
  chat?: Chat | null;
  attachments?: Attachment[];
  /** Skill-expanded prompt for the model; the transcript keeps the typed one. */
  promptOverride?: string;
  /** Runs once the chat exists, in the batch that selects it. */
  reveal?: () => void;
}

export interface ChatsController {
  activeChat: Chat | null;
  setActiveChat: Dispatch<SetStateAction<Chat | null>>;
  activeChatRef: RefObject<Chat | null>;
  /** Refetch the shared chat list (after a change this window made). */
  reloadChatList: () => void;
  activeChatReloadKey: number;
  setActiveChatReloadKey: Dispatch<SetStateAction<number>>;
  chatSettingsOpen: boolean;
  setChatSettingsOpen: Dispatch<SetStateAction<boolean>>;
  chatsUnread: number;
  handleSelectChat: (chat: Chat) => Promise<void>;
  selectChatById: (id: number) => Promise<void>;
  handleArchiveChats: (ids: number[]) => Promise<void>;
  refreshActiveChat: () => Promise<void>;
  toggleChatPin: () => Promise<void>;
  handleRenameChat: (id: number, title: string) => Promise<void>;
  handleStartChat: (
    prompt: string,
    roleName?: string | null,
    opts?: StartChatOptions,
  ) => Promise<void>;
  startChatFromHome: (
    prompt: string,
    roleName?: string | null,
    opts?: StartChatOptions,
  ) => Promise<void>;
  handleOpenChatNotes: (chat: Chat) => Promise<void>;
  handleStreamComplete: (chatId: number) => Promise<void>;
  /** `OPEN_CHAT_EVENT`, routed here by the app shell when this view is active. */
  openFromEvent: (chat: Chat) => void;
  setRoleForActive: (roleName: string | null) => Promise<void>;
  sectionUrl: () => string;
  syncFromRoute: (r: AppRoute) => void;
  startNew: () => void;
}

export function useChatsController(deps: ChatsControllerDeps): ChatsController {
  const route = useRouteSource();
  const {
    sidebarMode,
    atHome,
    isViewing,
    setSidebarMode,
    setAtHome,
    closeMobileNav,
  } = deps;

  const [activeChat, setActiveChat] = useState<Chat | null>(null);
  const [activeChatReloadKey, setActiveChatReloadKey] = useState(0);
  const [chatSettingsOpen, setChatSettingsOpen] = useState(false);
  // The chat list is a store shared with ChatList, so the mode switcher can
  // badge the Chats tab even when that list isn't mounted.
  useStoreVersion(chatListStore);
  const chatsUnread = chatListStore.unread();

  // Mirror activeChat into a ref for the (registered-once) event subscription.
  const activeChatRef = useRef<Chat | null>(activeChat);
  // Another copy of this chat (a pane beside) changed its transcript.
  useTranscriptReload("chat", () => activeChatRef.current?.id ?? null, () => setActiveChatReloadKey((k) => k + 1));
  useEffect(() => {
    activeChatRef.current = activeChat;
  }, [activeChat]);
  // Set while a `/chats/<slug>` entry is being resolved on Back/Forward, so the
  // URL effect doesn't push the chat still on screen over the entry being
  // entered (it re-runs when the mode switches to Chats). Cleared just before
  // the resolved chat is selected.
  const pendingChatRouteRef = useRef(false);

  function reloadChatList(): void {
    chatListStore.refresh();
  }

  // A side chat opened and left without being used is discarded, so starting
  // one to "just look" leaves nothing behind. The server decides what counts
  // as used (a message, a rename, a reminder…) and keeps those (409).
  // With panes side by side, another copy may still show it: kept then.
  const lastViewedRef = useRef<Chat | null>(null);
  const viewingId = !atHome && sidebarMode === "chats" ? (activeChat?.id ?? null) : null;
  // Declared before the discard effect: React runs this release first.
  useEffect(() => (viewingId == null ? undefined : holdView(`chat:${viewingId}`)), [viewingId]);
  useEffect(() => {
    const viewing = !atHome && sidebarMode === "chats" ? activeChat : null;
    const prev = lastViewedRef.current;
    lastViewedRef.current = viewing;
    if (!prev || prev.id === viewing?.id) return;
    if (prev.parent_topic_id == null && !prev.seed_content) return;
    if (isViewHeld(`chat:${prev.id}`)) return;
    // Its first message may still be on its way.
    if (streamStore.isStreaming(convKey("chat", prev.id))) return;
    api.sideChats
      .discard(prev.id)
      .then(() => {
        reloadChatList();
        setActiveChat((cur) => (cur?.id === prev.id ? null : cur));
      })
      .catch(() => {
        // kept: it was used
      });
  }, [activeChat, sidebarMode, atHome]);

  // activeChat -> /chats/<slug>.
  useEffect(() => {
    if (atHome) return;
    if (sidebarMode !== "chats" || !activeChat) return;
    if (pendingChatRouteRef.current) return;
    const target = chatUrl(activeChat);
    const loc = route.location();
    if (loc.pathname === target) return;
    if (loc.pathname === `/chats/id/${activeChat.public_id}`) {
      route.navigate(target + loc.search + loc.hash, { replace: true });
    } else {
      route.navigate(target);
    }
  }, [route, activeChat, sidebarMode, atHome]);

  // Live sync across windows: chat changes arrive over the shared event bus.
  // `chatListStore` refetches the list itself; this keeps what depends on the
  // open chat. The topics controller's handler keeps the topic branches of the
  // event types both sections share; a chat id wins over a topic or agent id.
  useEffect(() => {
    // A chat turn changed in the chat the user is viewing (e.g. a linked agent
    // posted into it): keep it read before the list refetches, so its unread
    // badge doesn't resurrect when the user navigates away.
    const offHook = chatListStore.onBusEvent(async (event) => {
      if (event.type !== "message.changed" || event.chat_id == null) return;
      if (!isViewing("chat", event.chat_id) || !windowFocused()) return;
      try {
        await api.chats.markRead(event.chat_id);
      } catch {
        // non-fatal
      }
    });
    eventBus.start();
    const off = eventBus.subscribe((event) => {
      if (event.type === "chat.changed") {
        // A chat's own metadata moved — most often auto-naming replacing the
        // placeholder title. Refresh the open chat if it's this one.
        const active = activeChatRef.current;
        if (active && (event.chat_id == null || event.chat_id === active.id)) {
          void (async () => {
            try {
              setActiveChat(await api.chats.get(active.id));
            } catch {
              // chat may have been deleted in another window; ignore
            }
          })();
        }
      } else if (event.type === "message.changed") {
        // Shown in this workspace, on screen or in a hidden tab: remount the
        // panel so it re-fetches from scratch.
        if (event.chat_id != null && activeChatRef.current?.id === event.chat_id) {
          setActiveChatReloadKey((k) => k + 1);
        }
      } else if (event.type === "stream.started") {
        if (event.chat_id != null) {
          streamStore.setRemoteStreaming(convKey("chat", event.chat_id), true);
        }
      } else if (event.type === "stream.ended") {
        if (event.chat_id != null) {
          streamStore.setRemoteStreaming(convKey("chat", event.chat_id), false);
        }
      }
    });
    return () => {
      off();
      offHook();
    };
  }, []);

  // A side chat was started (or picked) from a topic: leave for Chats and open it.
  function openFromEvent(chat: Chat): void {
    setAtHome(false);
    setSidebarMode("chats");
    reloadChatList();
    void handleSelectChat(chat);
  }

  // The chat branch of the stream completion (`useReadSync`): keep the chat
  // read if the user is watching it, then refresh the list badges.
  async function handleStreamComplete(id: number): Promise<void> {
    if (isViewing("chat", id) && windowFocused()) {
      try {
        await api.chats.markRead(id);
      } catch {
        // non-fatal
      }
    }
    reloadChatList();
  }

  async function handleOpenChatNotes(chat: Chat): Promise<void> {
    await handleSelectChat(chat);
    openNotes("chat", chat.id);
  }

  async function handleSelectChat(chat: Chat): Promise<void> {
    closeMobileNav();
    setActiveChat(chat);
    try {
      await api.chats.markRead(chat.id);
      reloadChatList();
    } catch {
      // non-fatal
    }
  }

  // Select a chat known only by its id (a search hit, a fired reminder). A chat
  // deleted since then throws, and the caller decides what that means.
  async function selectChatById(id: number): Promise<void> {
    await handleSelectChat(await api.chats.get(id));
  }

  async function handleArchiveChats(ids: number[]): Promise<void> {
    await Promise.all(ids.map((id) => api.chats.archive(id)));
    if (activeChat && ids.includes(activeChat.id)) setActiveChat(null);
    reloadChatList();
  }

  // Re-fetch the active chat + nudge the list (after rename / pin / clear).
  async function refreshActiveChat(): Promise<void> {
    reloadChatList();
    const active = activeChatRef.current;
    if (!active) return;
    try {
      setActiveChat(await api.chats.get(active.id));
    } catch {
      // chat may have been deleted elsewhere; ignore
    }
  }

  async function toggleChatPin(): Promise<void> {
    if (!activeChat) return;
    const updated = await api.chats.update(activeChat.id, { pinned: !activeChat.pinned });
    setActiveChat(updated);
    reloadChatList();
  }

  async function handleRenameChat(id: number, title: string): Promise<void> {
    const updated = await api.chats.update(id, { title });
    if (activeChatRef.current?.id === id) setActiveChat(updated);
    reloadChatList();
  }

  // Start hero: create a fresh chat and immediately send the user's first
  // prompt. Streaming is kicked off through the global store so it survives the
  // switch to the newly-mounted ChatSessionPanel. `autoname` marks the title as
  // a placeholder, so the backend replaces it with one derived from this prompt
  // while the answer is still streaming.
  async function handleStartChat(
    prompt: string,
    roleName: string | null = null,
    opts: StartChatOptions = {},
  ): Promise<void> {
    const text = prompt.trim();
    const attachments = opts.attachments ?? [];
    if (!text && attachments.length === 0) return;
    let chat = opts.chat ?? null;
    if (!chat) {
      chat = await api.chats.create({ title: "New chat", autoname: true, role: roleName });
    } else if ((chat.role ?? null) !== roleName) {
      // The role may have been picked after the draft chat was created.
      chat = await api.chats.update(chat.id, { role: roleName });
    }
    opts.reveal?.();
    setActiveChat(chat);
    reloadChatList();
    void streamStore.start(
      convKey("chat", chat.id),
      text || "(attachment attached)",
      opts.promptOverride,
      attachments,
    );
  }

  // The "New chat" card's inline composer: create + stream, then reveal the chat.
  async function startChatFromHome(
    prompt: string,
    roleName: string | null = null,
    opts: StartChatOptions = {},
  ): Promise<void> {
    // Leave home only once the chat exists, in the batch that selects it.
    // Switching first would commit the chat still open in Chats, and the URL
    // effect would push an entry for it ahead of the new one.
    await handleStartChat(prompt, roleName, {
      ...opts,
      reveal: () => {
        setAtHome(false);
        setSidebarMode("chats");
      },
    });
  }

  // The chats branch of App's shared role persistence (`setRoleForActive`).
  async function setRoleForActive(roleName: string | null): Promise<void> {
    if (!activeChat) return;
    const updated = await api.chats.update(activeChat.id, { role: roleName });
    if (activeChatRef.current?.id === activeChat.id) setActiveChat(updated);
  }

  // Where section navigation lands: the open chat, else the start surface.
  function sectionUrl(): string {
    return activeChatRef.current ? chatUrl(activeChatRef.current) : "/chats";
  }

  // The chats branch of App's mount + back/forward URL sync. A bare `/chats`
  // drops the selection so the start hero shows, as `/live` and `/agents` do.
  function syncFromRoute(r: AppRoute): void {
    const slug = r.chatSlug;
    const publicId = r.chatPublicId;
    if (!slug && !publicId) {
      setActiveChat(null);
      return;
    }
    if (activeChatRef.current?.slug === slug) return;
    pendingChatRouteRef.current = true;
    void (async () => {
      try {
        const c = publicId
          ? await api.chats.getByPublicId(publicId)
          : await api.chats.getBySlug(slug!);
        pendingChatRouteRef.current = false;
        setActiveChat(c);
        try {
          await api.chats.markRead(c.id);
          reloadChatList();
        } catch {
          // non-fatal
        }
      } catch {
        // unknown slug — ignore
      } finally {
        pendingChatRouteRef.current = false;
      }
    })();
  }

  // Drop the selection to reveal the chat start hero.
  function startNew(): void {
    setActiveChat(null);
    // Push rather than leave the chat's URL behind: a reload would reopen it,
    // and Back should return to the chat you were reading.
    if (route.location().pathname !== "/chats") route.navigate("/chats");
  }

  return {
    activeChat,
    setActiveChat,
    activeChatRef,
    reloadChatList,
    activeChatReloadKey,
    setActiveChatReloadKey,
    chatSettingsOpen,
    setChatSettingsOpen,
    chatsUnread,
    handleSelectChat,
    selectChatById,
    handleArchiveChats,
    refreshActiveChat,
    toggleChatPin,
    handleRenameChat,
    handleStartChat,
    startChatFromHome,
    handleOpenChatNotes,
    handleStreamComplete,
    openFromEvent,
    setRoleForActive,
    sectionUrl,
    syncFromRoute,
    startNew,
  };
}
