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

/** Resolve `url` (absolute path, `?query`, `#hash`...) against `base`. */
export function resolveLoc(url: string, base: Loc = { pathname: "/", search: "", hash: "" }): Loc {
  const u = new URL(url, "http://route.invalid" + locHref(base));
  return { pathname: u.pathname, search: u.search, hash: u.hash };
}

function listen(events: string[], callback: () => void): () => void {
  for (const event of events) window.addEventListener(event, callback);
  return () => {
    for (const event of events) window.removeEventListener(event, callback);
  };
}

/** The window's own history: the address bar, popstate and `precursor:navigate`. */
export const browserRouteSource: RouteSource = {
  location: () => {
    const { pathname, search, hash } = window.location;
    return { pathname, search, hash };
  },
  navigate(url, { replace = false, resync = false } = {}) {
    if (replace) history.replaceState(null, "", url);
    else history.pushState(null, "", url);
    window.dispatchEvent(new Event("precursor:navigate"));
    if (resync) window.dispatchEvent(new PopStateEvent("popstate"));
  },
  subscribe: (callback) => listen(["popstate", "hashchange", "precursor:navigate"], callback),
  onPop: (callback) => listen(["popstate"], callback),
};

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
  const changed = new Set<() => void>();
  const popped = new Set<() => void>();
  const add = (set: Set<() => void>, callback: () => void) => {
    set.add(callback);
    return () => void set.delete(callback);
  };
  const emit = (pop: boolean) => {
    if (pop) for (const callback of [...popped]) callback();
    for (const callback of [...changed]) callback();
  };
  const go = (delta: number) => {
    const next = index + delta;
    if (next < 0 || next >= stack.length) return;
    index = next;
    emit(true);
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
      emit(resync);
    },
    subscribe: (callback) => add(changed, callback),
    onPop: (callback) => add(popped, callback),
    back: () => go(-1),
    forward: () => go(1),
    entries: () => ({ urls: stack.map(locHref), index }),
  };
}
