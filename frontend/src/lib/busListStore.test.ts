import { describe, expect, it, vi } from "vitest";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import { fakeEventBus as fakeBus } from "./fakeEventBus";

vi.mock("./api", () => ({ api: {} }));

class NameStore extends BusListStore<string> {
  fetch = vi.fn<() => Promise<string[]>>(async () => ["a", "b"]);
  protected fetchAll(): Promise<string[]> {
    return this.fetch();
  }
  protected refetchOn(event: BusEvent): boolean {
    return event.type === "chat.changed";
  }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const changed: BusEvent = { type: "chat.changed", chat_id: 1 };

/** Hold the store's next fetch until the returned function answers it. */
function holdNextFetch(store: NameStore): (items: string[]) => void {
  let resolve: (items: string[]) => void = () => {};
  store.fetch.mockImplementationOnce(() => new Promise((r) => (resolve = r)));
  return (items) => resolve(items);
}

/** A subscribed store on a fake bus, recording each applied load's `viaBus`. */
function watchedStore() {
  const bus = fakeBus();
  const store = new NameStore(bus);
  const loaded = vi.fn();
  store.onLoaded(loaded);
  store.subscribe(() => {});
  const tags = () => loaded.mock.calls.map((c) => c[1]);
  return { bus, store, loaded, tags };
}

describe("BusListStore", () => {
  it("shows a local mutation to every subscriber at once", async () => {
    const store = new NameStore(fakeBus());
    const first = vi.fn();
    const second = vi.fn();
    store.subscribe(first);
    store.subscribe(second);
    await store.load();
    first.mockClear();
    second.mockClear();
    store.patch((prev) => [...(prev ?? []), "c"]);
    expect(store.list()).toEqual(["a", "b", "c"]);
    expect(first).toHaveBeenCalledOnce();
    expect(second).toHaveBeenCalledOnce();
  });

  it("refetches once per bus event whatever the number of subscribers", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    store.subscribe(() => {});
    store.subscribe(() => {});
    store.subscribe(() => {});
    expect(bus.size()).toBe(1);
    bus.emit(changed);
    await flush();
    expect(store.fetch).toHaveBeenCalledOnce();
    expect(store.list()).toEqual(["a", "b"]);
  });

  it("ignores events the list does not follow", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    store.subscribe(() => {});
    bus.emit({ type: "topic.changed", topic_id: 1 });
    await flush();
    expect(store.fetch).not.toHaveBeenCalled();
  });

  it("leaves the bus when the last listener unsubscribes, and rejoins on the next", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const offA = store.subscribe(() => {});
    const offB = store.subscribe(() => {});
    offA();
    offA(); // a second call must not count twice
    expect(bus.size()).toBe(1);
    offB();
    expect(bus.size()).toBe(0);
    bus.emit(changed);
    await flush();
    expect(store.fetch).not.toHaveBeenCalled();
    store.subscribe(() => {});
    expect(bus.size()).toBe(1);
    bus.emit(changed);
    await flush();
    expect(store.fetch).toHaveBeenCalledOnce();
  });

  it("awaits event hooks before the refetch and runs loaded hooks after it", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const order: string[] = [];
    store.onBusEvent(async () => {
      await flush();
      order.push("hook");
    });
    store.onLoaded((items, viaBus) => {
      order.push(`loaded:${items.length}:${viaBus}`);
    });
    store.fetch.mockImplementation(async () => {
      order.push("fetch");
      return ["x"];
    });
    store.subscribe(() => {});
    bus.emit(changed);
    await flush();
    await flush();
    expect(order).toEqual(["hook", "fetch", "loaded:1:true"]);
  });

  it("keeps a local patch over a response that started before it", async () => {
    const store = new NameStore(fakeBus());
    let resolve: (items: string[]) => void = () => {};
    store.fetch.mockImplementation(() => new Promise((r) => (resolve = r)));
    const pending = store.load();
    store.patch(["local"]);
    resolve(["stale"]);
    await pending;
    expect(store.list()).toEqual(["local"]);
  });

  it("records a failed load and clears it on the next success", async () => {
    const store = new NameStore(fakeBus());
    store.fetch.mockRejectedValueOnce(new Error("boom"));
    await expect(store.load()).rejects.toThrow("boom");
    expect(store.error()).toBe("boom");
    expect(store.list()).toBeNull();
    await store.load();
    expect(store.error()).toBeNull();
    expect(store.list()).toEqual(["a", "b"]);
  });

  it("reports a first load in flight", async () => {
    const store = new NameStore(fakeBus());
    const pending = store.load();
    expect(store.loading()).toBe(true);
    await pending;
    expect(store.loading()).toBe(false);
  });

});

describe("BusListStore load scheduling", () => {
  it("refetches when a local patch discards a bus fetch in flight", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const resolve = holdNextFetch(store);
    store.fetch.mockResolvedValueOnce(["remote", "new"]);
    store.subscribe(() => {});
    bus.emit(changed);
    await flush();
    store.patch(["local"]);
    resolve(["stale"]);
    await vi.waitFor(() => expect(store.fetch).toHaveBeenCalledTimes(2), { timeout: 2000 });
    await vi.waitFor(() => expect(store.list()).toEqual(["remote", "new"]));
  });

  it("does not refetch when a newer load followed the patch", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const resolve = holdNextFetch(store);
    store.subscribe(() => {});
    bus.emit(changed);
    await flush();
    store.patch(["local"]);
    const pending = store.load();
    resolve(["stale"]);
    await pending;
    await new Promise((r) => setTimeout(r, 500));
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(store.list()).toEqual(["a", "b"]);
  });

  it("fetches a local refresh at once, untagged, even right after a bus refetch", async () => {
    const { bus, store, tags } = watchedStore();
    bus.emit(changed);
    await flush();
    store.refresh();
    await flush();
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(tags()).toEqual([true, false]);
  });

  it("shares the load in flight with views mounting at the same time", async () => {
    const store = new NameStore(fakeBus());
    const [a, b] = await Promise.all([store.loadShared(), store.loadShared()]);
    expect(store.fetch).toHaveBeenCalledOnce();
    expect(a).toEqual(b);
  });

  it("folds loads asked for mid-flight into one follow-up fetch", async () => {
    const store = new NameStore(fakeBus());
    const resolve = holdNextFetch(store);
    const first = store.load();
    const later = [store.load(), store.load(), store.load()];
    expect(store.fetch).toHaveBeenCalledOnce();
    resolve(["old"]);
    await first;
    await Promise.all(later);
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(store.list()).toEqual(["a", "b"]);
  });

  it("tags a follow-up as bus-triggered when a bus event joined it", async () => {
    const { bus, store, loaded, tags } = watchedStore();
    const resolve = holdNextFetch(store);
    const local = store.load();
    bus.emit(changed);
    await flush();
    resolve(["local"]);
    await local;
    await vi.waitFor(() => expect(loaded).toHaveBeenCalledTimes(2));
    expect(tags()).toEqual([false, true]);
  });

  it("runs a bus load's hooks as bus-triggered even when a local load follows it", async () => {
    const { bus, store, tags } = watchedStore();
    const resolve = holdNextFetch(store);
    bus.emit(changed);
    await flush();
    const local = store.load();
    resolve(["bus"]);
    await local;
    expect(tags()).toEqual([true, false]);
  });

  it("lets a bus load's hook load again while a follow-up is queued", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    let reloaded = false;
    store.onLoaded(async (_items, viaBus) => {
      if (!viaBus || reloaded) return;
      reloaded = true;
      await store.load(); // like the agents mark-read hook
    });
    store.subscribe(() => {});
    const resolve = holdNextFetch(store);
    bus.emit(changed);
    await flush();
    const queued = store.load(); // a follow-up waiting on the bus fetch
    resolve(["bus"]);
    await queued;
    await vi.waitFor(() => expect(reloaded).toBe(true));
    await vi.waitFor(() => expect(store.loading()).toBe(false));
  });

  it("fetches anew for a reader returning while a pre-leave load is still pending", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const off = store.subscribe(() => {});
    const resolve = holdNextFetch(store);
    const before = store.loadShared();
    off(); // the last reader leaves; a remote change now goes unseen
    store.fetch.mockResolvedValueOnce(["after change"]);
    store.subscribe(() => {});
    const [first, second] = [store.loadShared(), store.loadShared()];
    resolve(["before change"]);
    await before;
    expect(await first).toEqual(["after change"]);
    expect(await second).toEqual(["after change"]);
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(store.list()).toEqual(["after change"]);
  });
});

