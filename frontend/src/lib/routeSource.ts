// Where a mounted view reads and writes its route. The app's routes (parsers in
// lib/routes.ts) work on a `Loc`, never on `window.location`, so several views
// can each follow their own route: the visible one on the browser history, a
// hidden one on a memory source.

/** The parts of a URL the routes care about. */
export interface Loc {
  pathname: string;
  search: string;
  hash: string;
}

export interface NavigateOptions {
  /** Replace the current entry instead of pushing a new one. */
  replace?: boolean;
  /**
   * Also notify `onPop` listeners, so the app re-syncs its state from the new
   * URL as it does on Back/Forward (an in-app link to another discussion).
   */
  resync?: boolean;
}

export interface RouteSource {
  location(): Loc;
  /**
   * Write the route. Push by default so Back walks the change; `replace` for
   * normalising the current entry. Doesn't notify `onPop` unless `resync`.
   */
  navigate(url: string, opts?: NavigateOptions): void;
  /** Every change of the route: navigate, Back/Forward, a hash change. */
  subscribe(callback: () => void): () => void;
  /** Changes the app didn't write itself (Back/Forward), after which it re-syncs from the URL. */
  onPop(callback: () => void): () => void;
}


/** `pathname + search + hash`, the in-app URL of a location. */
export function locHref(loc: Loc): string {
  return loc.pathname + loc.search + loc.hash;
}

const ORIGIN = "http://route.invalid";

/** Resolve `url` (absolute path, `?query`, `#hash`...) against `base`. */
export function resolveLoc(url: string, base: Loc = { pathname: "/", search: "", hash: "" }): Loc {
  // Prefix a path with the origin: `//a/b` would otherwise parse as a host.
  const u = new URL(url.startsWith("/") ? ORIGIN + url : url, ORIGIN + locHref(base));
  return { pathname: u.pathname, search: u.search, hash: u.hash };
}

// The listeners of a source. Every source notifies the same way: the `onPop`
// listeners first (the app re-syncs its state), then each `subscribe` listener
// once. Shared with the tab sources (lib/tabsStore.ts).
export function createListeners(onFirst = () => {}, onLast = () => {}) {
  const changed = new Set<() => void>();
  const popped = new Set<() => void>();
  const add = (set: Set<() => void>, callback: () => void) => {
    if (changed.size + popped.size === 0) onFirst();
    set.add(callback);
    return () => {
      if (set.delete(callback) && changed.size + popped.size === 0) onLast();
    };
  };
  return {
    subscribe: (callback: () => void) => add(changed, callback),
    onPop: (callback: () => void) => add(popped, callback),
    emit(pop: boolean) {
      if (pop) for (const callback of [...popped]) callback();
      for (const callback of [...changed]) callback();
    },
  };
}

const WINDOW_EVENTS = ["popstate", "hashchange", "precursor:navigate"];

function createBrowserRouteSource(): RouteSource {
  // `navigate` with `resync` fires `precursor:navigate` then `popstate`. The
  // popstate notifies, so the first event is skipped to notify once.
  let resyncing = false;
  const onWindowEvent = (event: Event) => {
    if (resyncing && event.type === "precursor:navigate") return;
    listeners.emit(event.type === "popstate");
  };
  // Listen to the window only while someone listens to the source.
  const listeners = createListeners(
    () => WINDOW_EVENTS.forEach((type) => window.addEventListener(type, onWindowEvent)),
    () => WINDOW_EVENTS.forEach((type) => window.removeEventListener(type, onWindowEvent)),
  );
  return {
    location: () => {
      const { pathname, search, hash } = window.location;
      return { pathname, search, hash };
    },
    navigate(url, { replace = false, resync = false } = {}) {
      if (replace) history.replaceState(null, "", url);
      else history.pushState(null, "", url);
      resyncing = resync;
      try {
        window.dispatchEvent(new Event("precursor:navigate"));
      } finally {
        resyncing = false;
      }
      if (resync) window.dispatchEvent(new PopStateEvent("popstate"));
    },
    subscribe: listeners.subscribe,
    onPop: listeners.onPop,
  };
}

/** The window's own history: the address bar, popstate, hashchange and `precursor:navigate`. */
export const browserRouteSource: RouteSource = createBrowserRouteSource();

export interface MemoryRouteSource extends RouteSource {
  back(): void;
  forward(): void;
  /** The entries and the current index, oldest first. */
  entries(): { urls: string[]; index: number };
}

/** A route kept in memory, with its own Back/Forward stack (a view that isn't on screen). */
export function createMemoryRouteSource(initialUrl = "/"): MemoryRouteSource {
  const stack: Loc[] = [resolveLoc(initialUrl)];
  let index = 0;
  const listeners = createListeners();
  const go = (delta: number) => {
    const next = index + delta;
    if (next < 0 || next >= stack.length) return;
    index = next;
    listeners.emit(true);
  };
  return {
    location: () => ({ ...stack[index] }),
    navigate(url, { replace = false, resync = false } = {}) {
      const loc = resolveLoc(url, stack[index]);
      if (replace) stack[index] = loc;
      else {
        stack.splice(index + 1, stack.length, loc);
        index = stack.length - 1;
      }
      listeners.emit(resync);
    },
    subscribe: listeners.subscribe,
    onPop: listeners.onPop,
    back: () => go(-1),
    forward: () => go(1),
    entries: () => ({ urls: stack.map(locHref), index }),
  };
}
