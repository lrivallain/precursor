import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { AgentSession } from "./types";

/** The agent roster (sessions, statuses, unread counts). */
export class AgentListStore extends BusListStore<AgentSession> {
  protected readonly fallbackError = "Could not load agents.";

  protected fetchAll(): Promise<AgentSession[]> {
    return api.agents.list();
  }

  protected refetchOn(event: BusEvent): boolean {
    switch (event.type) {
      // Workflow steps run as agent sessions, so the roster moves with the run.
      case "agent.changed":
      case "workflow.changed":
        return true;
      // A chat id wins over an agent id, as in the chat list.
      case "read.changed":
        return event.chat_id == null && event.agent_session_id != null;
      default:
        return false;
    }
  }
}

export const agentListStore = new AgentListStore();
