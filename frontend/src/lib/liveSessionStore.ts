import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { MeetingSession } from "./types";

/** Live meeting sessions, loaded the first time the Live section opens. */
export class LiveSessionStore extends BusListStore<MeetingSession> {
  protected fetchAll(): Promise<MeetingSession[]> {
    return api.meetings.listSessions();
  }

  // Until the section has loaded the list, nobody needs it kept current.
  protected refetchOn(event: BusEvent): boolean {
    return event.type === "meeting.changed" && this.list() !== null;
  }
}

export const liveSessionStore = new LiveSessionStore();
