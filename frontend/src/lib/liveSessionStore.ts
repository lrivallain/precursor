import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import { liveCaptureStore } from "./liveCaptureStore";
import type { MeetingSession } from "./types";

/** Live meeting sessions, loaded the first time the Live section opens. */
export class LiveSessionStore extends BusListStore<MeetingSession> {
  // The capture outlives its view: every fresh list tells it whether its
  // session was archived, deleted or ended elsewhere.
  protected async fetchAll(): Promise<MeetingSession[]> {
    const list = await api.meetings.listSessions();
    liveCaptureStore.reconcile(list);
    return list;
  }

  // Until the section has loaded the list, nobody needs it kept current; a
  // running capture does, since its session may be gone or ended.
  protected refetchOn(event: BusEvent): boolean {
    return (
      event.type === "meeting.changed" &&
      (this.list() !== null || liveCaptureStore.sessionId !== null)
    );
  }
}

export const liveSessionStore = new LiveSessionStore();
