import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { Collection, TopicNode } from "./types";

/**
 * Every topic, as a tree. It doubles as the app-wide topic lookup (unread
 * totals, notification titles, URL slug paths), so it is never scoped to a
 * collection; the sidebar filters it at the point of use.
 */
export class TopicTreeStore extends BusListStore<TopicNode> {
  protected fetchAll(): Promise<TopicNode[]> {
    return api.topics.tree();
  }

  // A chat id wins over a topic or agent id on the event types the sections
  // share: those events belong to the chat list.
  protected refetchOn(event: BusEvent): boolean {
    switch (event.type) {
      case "topic.changed":
        return true;
      case "approval.changed":
      case "message.changed":
        return event.chat_id == null;
      case "read.changed":
        return event.chat_id == null && event.agent_session_id == null;
      default:
        return false;
    }
  }
}

/** Topic collections. They change only through this window's own actions. */
export class CollectionListStore extends BusListStore<Collection> {
  protected fetchAll(): Promise<Collection[]> {
    return api.collections.list();
  }

  protected refetchOn(): boolean {
    return false;
  }
}

export const topicTreeStore = new TopicTreeStore();
export const collectionListStore = new CollectionListStore();
