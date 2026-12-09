import { useEffect } from "react";
import { call } from "./apiClient";
import { BusListStore, type EventBusLike } from "./busListStore";
import type { BusEvent } from "./events";
import { useStoreVersion } from "./externalStore";
import type { SubSession } from "./subSessions";

// Events that can change a child's status, besides the sub-session event itself.
const STATUS_EVENTS = new Set<BusEvent["type"]>(["stream.started", "stream.ended", "agent.changed", "approval.changed"]);

/** A conversation's children, kept current by the bus. */
export class SubSessionChildrenStore extends BusListStore<SubSession> {
  constructor(
    private readonly publicId: string,
    bus?: EventBusLike,
  ) {
    super(bus);
  }

  protected fetchAll(): Promise<SubSession[]> {
    return call("GET /api/sessions/{public_id}/children", { path: { public_id: this.publicId } });
  }

  protected refetchOn(event: BusEvent): boolean {
    const list = this.list();
    if (list === null) return false;
    if (event.type === "sub-session.changed") return !event.parent_id || event.parent_id === this.publicId;
    // Status events concern any conversation: only worth a refetch with children to show.
    return list.length > 0 && STATUS_EVENTS.has(event.type);
  }
}

/** The conversation itself, for its parent link: set at spawn, so loaded once. */
class SubSessionSelfStore extends BusListStore<SubSession> {
  constructor(private readonly publicId: string) {
    super();
  }

  protected fetchAll(): Promise<SubSession[]> {
    return call("GET /api/sessions/{public_id}", { path: { public_id: this.publicId } }).then((s) => [s]);
  }

  protected refetchOn(): boolean {
    return false;
  }
}

// Bounded: one pair per conversation viewed; the oldest are dropped first.
const MAX_STORES = 50;
const stores = new Map<string, { children: SubSessionChildrenStore; self: SubSessionSelfStore }>();

function storesFor(publicId: string) {
  let pair = stores.get(publicId);
  if (pair) {
    stores.delete(publicId);
  } else {
    pair = { children: new SubSessionChildrenStore(publicId), self: new SubSessionSelfStore(publicId) };
  }
  stores.set(publicId, pair);
  while (stores.size > MAX_STORES) stores.delete(stores.keys().next().value as string);
  return pair;
}

/**
 * A conversation's place in the sub-session tree: the conversation that spawned
 * it (if any) and the ones it spawned, kept current by the event bus.
 */
export function useSubSessions(publicId: string): { parent: SubSession["parent"]; children: SubSession[] } {
  const { children, self } = storesFor(publicId);
  useStoreVersion(children);
  useStoreVersion(self);
  useEffect(() => {
    void children.loadShared().catch(() => undefined);
    void self.loadShared().catch(() => undefined);
  }, [children, self]);
  return { parent: self.list()?.[0]?.parent ?? null, children: children.list() ?? [] };
}
