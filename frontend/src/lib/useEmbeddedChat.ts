import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiErrorMessage } from "./api";
import { chatListStore } from "./chatListStore";
import { eventBus } from "./events";
import { convKey, streamStore } from "./streamStore";
import { useIsVisibleTab } from "./tabContext";
import type { Chat } from "./types";
import { windowFocused } from "./windowFocus";

export interface EmbeddedChat {
  chat: Chat | null;
  error: string | null;
  /** Bumped when the chat's messages changed elsewhere (the panel refetches in place). */
  reloadSignal: number;
  /** Refetch the chat itself (title, role, model, policy) and the chat list. */
  refresh: () => Promise<void>;
  /** Load it again after an error. */
  retry: () => void;
}

/** Mark the chat read and refetch the list: this window's own changes don't come back on the bus. */
async function markRead(chatId: number): Promise<void> {
  try {
    await api.chats.markRead(chatId);
  } catch {
    // non-fatal: it stays unread
  }
  chatListStore.refresh();
}

/**
 * A chat shown outside the Chats section, by its public id (#634): loaded, kept
 * current from the event bus, and marked read while it is on screen (opened,
 * a reply landing or a turn ending while the window has focus, the window
 * focused again), as the Chats section does for the chat it shows. Streaming
 * started elsewhere is already followed by every workspace's chats controller.
 */
export function useEmbeddedChat(publicId: string): EmbeddedChat {
  const [chat, setChat] = useState<Chat | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [reloadSignal, setReloadSignal] = useState(0);
  const visible = useRef(true);
  visible.current = useIsVisibleTab();

  useEffect(() => {
    let cancelled = false;
    setChat(null);
    setError(null);
    api.chats
      .getByPublicId(publicId)
      .then((loaded) => {
        if (cancelled) return;
        setChat(loaded);
        if (visible.current) void markRead(loaded.id);
      })
      .catch((err) => {
        if (!cancelled) setError(apiErrorMessage(err, "Could not open this chat."));
      });
    return () => {
      cancelled = true;
    };
  }, [publicId, attempt]);

  const chatId = chat?.id ?? null;
  const refresh = useCallback(async () => {
    if (chatId == null) return;
    try {
      setChat(await api.chats.get(chatId));
    } catch {
      // gone meanwhile (deleted in another window): keep what is shown
    }
    chatListStore.refresh();
  }, [chatId]);

  useEffect(() => {
    if (chatId == null) return;
    // Before the list refetches, so its unread badge doesn't come back.
    const offRead = chatListStore.onBusEvent(async (event) => {
      if (event.type !== "message.changed" || event.chat_id !== chatId) return;
      if (visible.current && windowFocused()) await api.chats.markRead(chatId).catch(() => {});
    });
    eventBus.start();
    const off = eventBus.subscribe((event) => {
      if (event.type === "message.changed" && event.chat_id === chatId) setReloadSignal((n) => n + 1);
      else if (event.type === "chat.changed" && (event.chat_id == null || event.chat_id === chatId)) void refresh();
    });
    return () => {
      off();
      offRead();
    };
  }, [chatId, refresh]);

  useEffect(() => {
    if (chatId == null) return;
    const shown = () => visible.current && windowFocused();
    // A turn run from this window ends without a bus event here.
    const key = convKey("chat", chatId);
    let wasStreaming = streamStore.isStreaming(key);
    const offStream = streamStore.subscribe(() => {
      const now = streamStore.isStreaming(key);
      if (wasStreaming && !now && shown()) void markRead(chatId);
      wasStreaming = now;
    });
    const onFocus = () => {
      if (visible.current) void markRead(chatId);
    };
    window.addEventListener("focus", onFocus);
    return () => {
      offStream();
      window.removeEventListener("focus", onFocus);
    };
  }, [chatId]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { chat, error, reloadSignal, refresh, retry };
}
