import type { OverlayHost } from "./plugins";
import { openChatById, openTopic } from "./sideChats";
import { OPEN_AGENT_EVENT } from "./useWorkspaceEvents";
import { workspaceRegistry } from "./workspaceRegistry";

/**
 * Open a topic, a chat or an agent a plugin names by id. They go through the
 * app-level open events (`useWorkspaceEvents`), so the focused tab switches
 * section and shows it, or the tab already showing it comes up.
 */
export const pluginOpeners: Pick<OverlayHost, "openTopic" | "openChat" | "openAgent"> = {
  openTopic: (topicId) => openTopic(topicId),
  openChat: (chatId) => {
    openChatById(chatId).catch((e: unknown) => console.warn("Plugin could not open chat", chatId, e));
  },
  openAgent: (agentId) => {
    window.dispatchEvent(new CustomEvent(OPEN_AGENT_EVENT, { detail: { id: agentId } }));
  },
};

/**
 * The host a plugin's overlay, its quick action and its composer strip and
 * actions get. Every call acts on the active workspace when it is made, so an
 * action that awaits first still lands in the view the user is in.
 */
export function overlayHost(activeSection: string): OverlayHost {
  return {
    activeSection,
    openSection: (id) => workspaceRegistry.dispatch((ws) => void ws.changeMode(id)),
    ...pluginOpeners,
  };
}
