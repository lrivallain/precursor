import { call } from "./apiClient";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type * as Api from "./generated/apiTypes";

/** A question an MCP server asks the user during a tool call (#730). */
export type Elicitation = Api.ElicitationRead;
export type ElicitationField = Api.ElicitationField;
export type ElicitationAction = Api.ElicitationAnswer["action"];
export type ElicitationContent = NonNullable<Api.ElicitationAnswer["content"]>;

/**
 * Every question waiting for the user, in all conversations: one list for the
 * cards of every view, the tab dots and the notifications. The server holds
 * them in memory only, so a refetch after a restart comes back empty.
 */
export class ElicitationListStore extends BusListStore<Elicitation> {
  protected fetchAll(): Promise<Elicitation[]> {
    return call("GET /api/elicitations");
  }

  // A question opened or closed; a turn's end closes whatever it left; the
  // stream came back (a question may have opened, or the server restarted).
  protected refetchOn(event: BusEvent): boolean {
    return ["elicitation.changed", "stream.ended", "bus.reconnected"].includes(event.type);
  }

  /** Answer one; it leaves the list whether this window won or another one did. */
  async answer(id: string, action: ElicitationAction, content?: ElicitationContent): Promise<void> {
    try {
      await call("POST /api/elicitations/{elicitation_id}", {
        path: { elicitation_id: id },
        body: { action, content: content ?? null },
      });
    } catch (err) {
      const status = (err as { status?: number }).status;
      // Gone (ended, timed out) or answered elsewhere: nothing left to answer here.
      if (status !== 404 && status !== 409) throw err;
    }
    this.patch((prev) => prev?.filter((e) => e.id !== id) ?? null);
  }
}

export const elicitationListStore = new ElicitationListStore();

/**
 * The host a link opens, as the browser reads it (punycode, the host `window.open`
 * goes to), so the card names the site the user lands on.
 */
export function linkHost(item: Pick<Elicitation, "url" | "url_host">): string {
  try {
    return new URL(item.url ?? "").hostname || (item.url_host ?? "");
  } catch {
    return item.url_host ?? "";
  }
}

/** The questions of one conversation still open, oldest first. */
export function elicitationsOf(
  list: Elicitation[] | null,
  kind: "topic" | "chat",
  id: number,
  now: number = Date.now(),
): Elicitation[] {
  return (list ?? []).filter(
    (e) =>
      (kind === "topic" ? e.topic_id === id : e.chat_id === id) && Date.parse(e.expires_at) > now,
  );
}
