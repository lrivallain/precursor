import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { Chat } from "./types";

/** The chat list, which also gives the Chats tab its unread badge. */
export class ChatListStore extends BusListStore<Chat> {
  protected fetchAll(): Promise<Chat[]> {
    return api.chats.list();
  }

  protected refetchOn(event: BusEvent): boolean {
    switch (event.type) {
      case "chat.changed":
        return true;
      case "approval.changed":
      case "message.changed":
      case "stream.ended":
      case "read.changed":
        return event.chat_id != null;
      default:
        return false;
    }
  }

  /** Total unread across chats (0 before the first load). */
  unread(): number {
    return (this.list() ?? []).reduce((n, c) => n + (c.unread_count ?? 0), 0);
  }
}

export const chatListStore = new ChatListStore();
