import type { BusListStore, EventBusLike } from "./busListStore";
import type { BusEvent } from "./events";

/** An event bus a test drives by hand, for the list store tests. */
export interface FakeEventBus extends EventBusLike {
  emit(event: BusEvent): void;
  /** Live subscriptions. */
  size(): number;
}

export function fakeEventBus(): FakeEventBus {
  const handlers = new Set<(event: BusEvent) => void>();
  return {
    start() {},
    subscribe(handler) {
      handlers.add(handler);
      return () => {
        handlers.delete(handler);
      };
    },
    emit(event) {
      for (const h of handlers) h(event);
    },
    size: () => handlers.size,
  };
}

/** A `vi.fn()` standing in for the store's API call. */
interface FetchMock {
  mock: { calls: unknown[] };
  mockClear(): void;
}

/**
 * Whether one `event` makes a fresh store refetch exactly once. `prime` loads
 * the list first, for stores that follow the bus only once loaded.
 */
export async function refetchesOn<T>(
  create: (bus: FakeEventBus) => BusListStore<T>,
  fetchAll: FetchMock,
  event: BusEvent,
  prime = false,
): Promise<boolean> {
  const bus = fakeEventBus();
  const store = create(bus);
  if (prime) await store.load();
  fetchAll.mockClear();
  const off = store.subscribe(() => {});
  bus.emit(event);
  await new Promise((resolve) => setTimeout(resolve, 0));
  off();
  return fetchAll.mock.calls.length === 1;
}
