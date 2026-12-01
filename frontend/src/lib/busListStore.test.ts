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

  it("refetches when a local patch discards a bus fetch in flight", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    let resolve: (items: string[]) => void = () => {};
    store.fetch.mockImplementationOnce(() => new Promise((r) => (resolve = r)));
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
    let resolve: (items: string[]) => void = () => {};
    store.fetch.mockImplementationOnce(() => new Promise((r) => (resolve = r)));
    store.subscribe(() => {});
    bus.emit(changed);
    await flush();
    store.patch(["local"]);
    await store.load();
    resolve(["stale"]);
    await new Promise((r) => setTimeout(r, 500));
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(store.list()).toEqual(["a", "b"]);
  });

  it("fetches a local refresh at once, untagged, even right after a bus refetch", async () => {
    const bus = fakeBus();
    const store = new NameStore(bus);
    const loaded = vi.fn();
    store.onLoaded(loaded);
    store.subscribe(() => {});
    bus.emit(changed);
    await flush();
    store.refresh();
    await flush();
    expect(store.fetch).toHaveBeenCalledTimes(2);
    expect(loaded.mock.calls.map((c) => c[1])).toEqual([true, false]);
  });
});

