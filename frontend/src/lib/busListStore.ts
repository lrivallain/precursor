import { coalesce, eventBus, type BusEvent, type CoalescedRunner } from "./events";
import { VersionedStore } from "./externalStore";

/** The slice of `eventBus` a store uses; tests pass a fake. */
export interface EventBusLike {
  start(): void;
  subscribe(handler: (event: BusEvent) => void): () => void;
}

/** Runs before the refetch an event triggers (e.g. mark the viewed item read). */
export type BusEventHook = (event: BusEvent) => void | Promise<void>;

/** Runs after a load applied a fresh list; `viaBus` when an event triggered it. */
export type LoadedHook<T> = (items: T[], viaBus: boolean) => void | Promise<void>;

/**
 * A list shared by every view of the window (topic tree, chats, agents...).
 *
 * One fetch and one `eventBus` subscription serve all readers: the store
 * subscribes to the bus when its first listener arrives and lets go when the
 * last one leaves. A matching event refetches through one coalesced runner, so
 * a burst costs one request whatever the number of readers. The bus drops
 * events this window sent itself, so local mutations must update the store
 * directly (`load()` or `patch()`); every reader then sees them at once.
 */
export abstract class BusListStore<T> extends VersionedStore {
  private items: T[] | null = null;
  private loadError: string | null = null;
  private inFlight = 0;
  // Bumped by every load and patch: a response started before a newer load or
  // a local patch must not overwrite it.
  private revision = 0;
  // Revisions of the newest load start and the newest patch, to tell whether
  // a bus fetch a patch discarded was followed by a fresher one.
  private lastLoadStart = 0;
  private lastPatch = 0;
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
    return this.inFlight > 0;
  }

  /** Fetch now; resolves with the fresh list, rejects (and records the error) on failure. */
  load(): Promise<T[]> {
    return this.fetchAndApply(false);
  }

  /** Refetch now, after a change this window made (errors stay in `error()`). */
  refresh(): void {
    void this.load().catch(() => {});
  }

  /** A periodic refetch: coalesced with the bus-triggered ones, never overlapping. */
  poll(): void {
    if (this.runner) this.runner();
    else this.refresh();
  }

  /** Apply a local change (a server response for one item, a removal...). */
  patch(next: T[] | null | ((prev: T[] | null) => T[] | null)): void {
    this.lastPatch = ++this.revision;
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

  /** Run `hook` after each applied load; awaited inside a bus-triggered refetch. */
  onLoaded(hook: LoadedHook<T>): () => void {
    this.loadedHooks.add(hook);
    return () => {
      this.loadedHooks.delete(hook);
    };
  }

  protected override onActive(): void {
    const runner = coalesce(async () => {
      await this.fetchAndApply(true).catch(() => {});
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
    this.offBus?.();
    this.offBus = null;
    this.runner?.cancel();
    this.runner = null;
  }

  private async fetchAndApply(viaBus: boolean): Promise<T[]> {
    const request = ++this.revision;
    this.lastLoadStart = request;
    // Readers show a first-load spinner from `loading()`; later loads keep the
    // list on screen, so they need no extra render.
    if (this.inFlight++ === 0 && this.items === null) this.notify();
    try {
      const next = await this.fetchAll();
      if (request !== this.revision) {
        // A local patch discarded this bus fetch and no load started since: the
        // remote change it carried would be lost, so fetch again.
        if (viaBus && this.lastPatch > request && this.lastLoadStart < this.lastPatch) {
          this.runner?.();
        }
        return next;
      }
      this.items = next;
      this.loadError = null;
      this.notify();
      const hooks = [...this.loadedHooks].map((hook) =>
        Promise.resolve().then(() => hook(next, viaBus)).catch(() => {}),
      );
      if (viaBus) await Promise.all(hooks);
      return next;
    } catch (err) {
      if (request === this.revision) {
        this.loadError = err instanceof Error ? err.message : this.fallbackError;
        this.notify();
      }
      throw err;
    } finally {
      if (--this.inFlight === 0 && this.items === null) this.notify();
    }
  }
}
