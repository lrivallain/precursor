import { useEffect } from "react";
import { agentListStore } from "./agentListStore";
import { api } from "./api";
import { notifyTopicReply } from "./appNotifications";
import { chatListStore } from "./chatListStore";
import { settingsStore } from "./settingsStore";
import { playCompletionSound } from "./sound";
import { streamStore } from "./streamStore";
import { topicTreeStore } from "./topicStores";
import { workspaceRegistry, type ViewedConversation, type WorkspaceHandle } from "./workspaceRegistry";

// Keeps read state in step with what's on screen: the single stream-completion
// callback (the stream store takes only one) and the mark-read on refocus.
// Called once, by the app shell; "on screen" is the active workspace's.
export function useReadSync(): void {
  // Whenever any stream finishes, the active workspace refreshes the list so
  // unread badges and updated_at timestamps reflect the new server state, and
  // marks the conversation read if it is the one on screen. A finished topic
  // turn then notifies if the user has switched away.
  useEffect(() => {
    streamStore.setOnComplete((key, ok) => void streamCompleted(key, ok));
    return () => streamStore.setOnComplete(null);
  }, []);

  // When this tab regains focus, mark whatever conversation it's showing read.
  // This is the complement to the focus-gated auto-marks: unread that piled up
  // while the tab was backgrounded clears the moment the user looks at it again,
  // and the read.changed broadcast keeps other tabs in sync. We listen for both
  // window focus (switching OS windows) and visibility (switching browser tabs).
  useEffect(() => {
    function markActiveRead(): void {
      void markViewedRead();
    }
    function onVisibility(): void {
      if (document.visibilityState === "visible") markActiveRead();
    }
    window.addEventListener("focus", markActiveRead);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("focus", markActiveRead);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);
}

/** A stream (`"<kind>:<id>"`) finished: hand it to the active workspace. */
export async function streamCompleted(key: string, ok: boolean): Promise<void> {
  if (ok && settingsStore.current()?.completion_sound_enabled) {
    playCompletionSound();
  }
  const [kind, rawId] = key.split(":");
  const id = Number(rawId);
  const conv = kind === "chat" ? "chat" : "topic";
  await workspaceRegistry.dispatch((ws) => ws.streamComplete(conv, id));
  // A pane beside the focused one showing it reads it too (once, when the
  // focused one doesn't already).
  const [first, ...others] = workspaceRegistry.visible();
  const viewing = (ws: WorkspaceHandle) => sameViewed(ws.currentlyViewed(), conv, id);
  const reader = first && !viewing(first) ? others.find(viewing) : undefined;
  if (reader) await reader.streamComplete(conv, id);
  if (conv === "topic") notifyTopicReply(id);
}

function sameViewed(v: ViewedConversation, kind: string, id: number): boolean {
  return v != null && v.kind === kind && v.id === id;
}

/** Mark the conversations on screen read, each once, in every visible pane. */
export async function markViewedRead(): Promise<void> {
  const seen = new Set<string>();
  for (const ws of workspaceRegistry.visible()) {
    const v = ws.currentlyViewed();
    if (v == null || seen.has(`${v.kind}:${v.id}`)) continue;
    seen.add(`${v.kind}:${v.id}`);
    await markRead(v);
  }
}

/** Mark one conversation read (nothing for null). */
export async function markRead(v: ViewedConversation): Promise<void> {
  if (v == null) return;
  try {
    if (v.kind === "chat") {
      await api.chats.markRead(v.id);
      chatListStore.refresh();
    } else if (v.kind === "topic") {
      await api.topics.markRead(v.id);
      await topicTreeStore.load();
    } else {
      await api.agents.markRead(v.id);
      await agentListStore.load().catch(() => undefined);
    }
  } catch {
    // non-fatal
  }
}
