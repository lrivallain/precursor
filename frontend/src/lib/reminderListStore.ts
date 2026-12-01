import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { ReminderItem } from "./types";

/**
 * The fired reminders awaiting acknowledgment. Shared so the sidebar of every
 * view reads one list, and the app shell notifies once per newly fired one.
 */
export class ReminderListStore extends BusListStore<ReminderItem> {
  protected fetchAll(): Promise<ReminderItem[]> {
    return api.reminders.list();
  }

  // A reminder was set, fired, or cleared (possibly by the background ticker).
  protected refetchOn(event: BusEvent): boolean {
    return event.type === "reminder.changed";
  }
}

export const reminderListStore = new ReminderListStore();
