import { useEffect } from "react";
import { OPEN_CHAT_EVENT, OPEN_TOPIC_EVENT, type OpenChatDetail, type OpenTopicDetail } from "./sideChats";
import { workspaceRegistry } from "./workspaceRegistry";

export const OPEN_AGENT_EVENT = "precursor:open-agent";
export const MESSAGE_JUMP_EVENT = "precursor:message-jump";

// The app-level window events any component may fire (open a topic, a chat or
// an agent; retry a message jump) go to the active workspace only, so a hidden
// workspace never switches section behind the user's back. Called once, by the
// app shell.
export function useWorkspaceEvents(): void {
  useEffect(() => {
    function onOpenTopic(e: Event): void {
      const id = (e as CustomEvent<OpenTopicDetail>).detail?.topicId;
      if (id == null) return;
      workspaceRegistry.dispatch((ws) => ws.openTopic(id));
    }
    function onOpenChat(e: Event): void {
      const chat = (e as CustomEvent<OpenChatDetail>).detail?.chat;
      if (!chat) return;
      workspaceRegistry.dispatch((ws) => ws.openChat(chat));
    }
    function onOpenAgent(e: Event): void {
      const detail = (e as CustomEvent<{ id: number | null; topicId?: number } | null>).detail;
      workspaceRegistry.dispatch((ws) =>
        ws.openAgentEvent({ id: detail?.id ?? null, topicId: detail?.topicId }),
      );
    }
    function onMessageJump(): void {
      workspaceRegistry.dispatch((ws) => ws.messageJump());
    }
    const listeners: [string, (e: Event) => void][] = [
      [OPEN_TOPIC_EVENT, onOpenTopic],
      [OPEN_CHAT_EVENT, onOpenChat],
      [OPEN_AGENT_EVENT, onOpenAgent],
      [MESSAGE_JUMP_EVENT, onMessageJump],
    ];
    for (const [name, fn] of listeners) window.addEventListener(name, fn);
    return () => {
      for (const [name, fn] of listeners) window.removeEventListener(name, fn);
    };
  }, []);
}
