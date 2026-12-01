import { coalesce, eventBus, type BusEvent, type CoalescedRunner } from "./events";
import { VersionedStore } from "./externalStore";

/** The slice of `eventBus` a store uses; tests pass a fake. */
export interface EventBusLike {
  start(): void;
  subscribe(handler: (event: BusEvent) => void): () => void;
}

/** Runs before the refetch an event triggers (e.g. mark the viewed item read). */
export type BusEventHook = (event: BusEvent) => void | Promise<void>;

/**
 * Runs after a load applied a fresh list; `viaBus` when a bus event asked for
 * that load (alone or merged with local requests).
 */
export type LoadedHook<T> = (items: T[], viaBus: boolean) => void | Promise<void>;

/** One fetch and whether its response was applied. */
interface Fetched<T> {
  items: T[];
  applied: boolean;
}

/**
 * A list shared by every view of the window (topic tree, chats, agents...).
 *
 * One fetch and one `eventBus` subscription serve all readers: the store
 * subscribes to the bus when its first listener arrives and lets go when the
 * last one leaves. A matching event refetches through one coalesced runner, so
 * a burst costs one request whatever the number of readers. The bus drops
 * events this window sent itself, so local mutations must update the store
 * directly (`load()` or `patch()`); every reader then sees them at once.
 *
 * Fetches never overlap: a load asked for while one is in flight becomes one
 * follow-up fetch, shared by every caller in the meantime, that starts once the
 * current one ends (so it still sees a change just made). It counts as
 * bus-triggered if any of its callers was.
 */
export abstract class BusListStore<T> extends VersionedStore {
  private items: T[] | null = null;
  private loadError: string | null = null;
  // Bumped by every fetch and patch: a response must not overwrite a local
  // patch applied while it was in flight.
  private revision = 0;
  private current: Promise<T[]> | null = null;
  // The fetch of `current`, without its loaded hooks: a follow-up waits on
  // this only, so a hook may load again without waiting on itself.
  private currentFetch: Promise<unknown> | null = null;
  private followUp: Promise<T[]> | null = null;
  private followUpViaBus = false;
  // Set when the last reader left: the bus was not followed since, so a load
  // already in flight may predate a remote change and must not be reused.
  private stale = false;
  private offBus: (() => void) | null = null;
  private runner: CoalescedRunner | null = null;
  private readonly eventHooks = new Set<BusEventHook>();
  private readonly loadedHooks = new Set<LoadedHook<T>>();

  constructor(private readonly bus: EventBusLike = eventBus) {
    super();
  }

  protected abstract fetchAll(): Promise<T[]>;

  /** Whether a bus event changes this list. */
  protected abstract refetchOn(event: BusEvent): boolean;

  /** Shown when a load fails without an `Error` message. */
  protected readonly fallbackError: string = "Could not load.";

  /** The list, or null until the first successful load. */
  list(): T[] | null {
    return this.items;
  }

  /** The last load's error, cleared by the next successful one. */
  error(): string | null {
    return this.loadError;
  }

  /** A load is in flight. */
  loading(): boolean {
    return this.current !== null;
  }

  /**
   * A list fetched after this call (after a change this window made);
   * rejects, and records the error, on failure.
   */
  load(): Promise<T[]> {
    return this.request(false);
  }

  /**
   * The load in flight if there is one, else a new one (a view mounting).
   * After the store went unread, the first call always fetches anew; readers
   * mounting with it share that fetch.
   */
  loadShared(): Promise<T[]> {
    if (this.stale) {
      this.stale = false;
      return this.load();
    }
    return this.followUp ?? this.current ?? this.load();
  }

  /** `load()` without waiting (errors stay in `error()`). */
  refresh(): void {
    void this.load().catch(() => {});
  }

  /** A periodic refetch: coalesced with the bus-triggered ones. */
  poll(): void {
    if (this.runner) this.runner();
    else this.refresh();
  }

  /** Apply a local change (a server response for one item, a removal...). */
  patch(next: T[] | null | ((prev: T[] | null) => T[] | null)): void {
    this.revision++;
    this.items = typeof next === "function" ? next(this.items) : next;
    this.notify();
  }

  /** Run `hook` on each matching bus event, before its refetch. */
  onBusEvent(hook: BusEventHook): () => void {
    this.eventHooks.add(hook);
    return () => {
      this.eventHooks.delete(hook);
    };
  }

  /** Run `hook` after each applied load; awaited when the load is bus-triggered. */
  onLoaded(hook: LoadedHook<T>): () => void {
    this.loadedHooks.add(hook);
    return () => {
      this.loadedHooks.delete(hook);
    };
  }

  protected override onActive(): void {
    const runner = coalesce(async () => {
      await this.request(true).catch(() => {});
    });
    this.runner = runner;
    this.bus.start();
    this.offBus = this.bus.subscribe((event) => {
      if (!this.refetchOn(event)) return;
      const hooks = [...this.eventHooks];
      if (hooks.length === 0) {
        runner();
        return;
      }
      void Promise.all(hooks.map((hook) => Promise.resolve().then(() => hook(event)).catch(() => {})))
        .then(() => runner());
    });
  }

  protected override onIdle(): void {
    this.stale = true;
    this.offBus?.();
    this.offBus = null;
    this.runner?.cancel();
    this.runner = null;
  }

  private request(viaBus: boolean): Promise<T[]> {
    const running = this.currentFetch;
    if (!running && !this.followUp) return this.start(viaBus);
    this.followUpViaBus ||= viaBus;
    this.followUp ??= (running ?? Promise.resolve())
      .catch(() => {})
      .then(() => {
        const asBus = this.followUpViaBus;
        this.followUp = null;
        this.followUpViaBus = false;
        return this.start(asBus);
      });
    return this.followUp;
  }

  private start(viaBus: boolean): Promise<T[]> {
    const fetched = this.fetchAndApply().finally(() => {
      if (this.current !== done) return;
      this.current = null;
      this.currentFetch = null;
      // A failed first load: readers drop the spinner.
      if (this.items === null) this.notify();
    });
    const done = fetched.then(async ({ items, applied }) => {
      if (applied) await this.runLoadedHooks(items, viaBus);
      // A local patch discarded this bus fetch: the remote change it carried
      // would be lost, so fetch again.
      else if (viaBus) void this.request(true).catch(() => {});
      return items;
    });
    this.current = done;
    this.currentFetch = fetched;
    // First load: readers show a spinner from `loading()`.
    if (this.items === null) this.notify();
    return done;
  }

  private async runLoadedHooks(items: T[], viaBus: boolean): Promise<void> {
    const hooks = [...this.loadedHooks].map((hook) =>
      Promise.resolve().then(() => hook(items, viaBus)).catch(() => {}),
    );
    if (viaBus) await Promise.all(hooks);
  }

  private async fetchAndApply(): Promise<Fetched<T>> {
    const request = ++this.revision;
    try {
      const items = await this.fetchAll();
      if (request !== this.revision) return { items, applied: false };
      this.items = items;
      this.loadError = null;
      this.notify();
      return { items, applied: true };
    } catch (err) {
      if (request === this.revision) {
        this.loadError = err instanceof Error ? err.message : this.fallbackError;
        this.notify();
      }
      throw err;
    }
  }
}
