import { locHref } from "./routeSource";

/** Where the tabs store reads and writes the window: the address bar and the storages. */
export interface TabsEnv {
  url(): string;
  /** The `pos` of the current browser history entry, when the app wrote it. */
  historyPos(): number | null;
  writeUrl(url: string, pos: number, replace: boolean): void;
  session: Pick<Storage, "getItem" | "setItem">;
  local: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  /** This load is a reload (or Back/Forward into the app) of the same window. */
  reloaded(): boolean;
  now(): number;
  newId(): string;
}

export const TABS_KEY = "precursor.tabs";
const PREVIOUS_KEY = "precursor.tabs.previous";
const WINDOW_KEY = "precursor.tabs.window";

function snapshotWindow(raw: string): string | null {
  try {
    return (JSON.parse(raw) as { windowId?: string }).windowId ?? null;
  } catch {
    return null;
  }
}

/** This window's id, kept across its reloads (sessionStorage). */
export function windowIdOf(env: TabsEnv): string {
  const id = env.session.getItem(WINDOW_KEY) ?? env.newId();
  env.session.setItem(WINDOW_KEY, id);
  return id;
}

// A reload's `pagehide` overwrote the snapshot with this window's own tabs: put
// back the one it replaced (the last window that really closed).
export function restoreSnapshotAfterReload(env: TabsEnv, windowId: string): void {
  const current = env.local.getItem(TABS_KEY);
  if (!current || snapshotWindow(current) !== windowId) return;
  const previous = env.local.getItem(PREVIOUS_KEY);
  if (previous) env.local.setItem(TABS_KEY, previous);
  else env.local.removeItem(TABS_KEY);
}

/**
 * Leave this window's tabs for the next window opened on `/`. Written on
 * every `pagehide`, so a reload writes it too: the reloaded window undoes its
 * own write on load (`restoreSnapshotAfterReload`), so the snapshot is the
 * last window actually closed.
 */
export function writeSnapshot(env: TabsEnv, windowId: string, state: object, version: number): void {
  const previous = env.local.getItem(TABS_KEY);
  if (previous && snapshotWindow(previous) !== windowId) env.local.setItem(PREVIOUS_KEY, previous);
  env.local.setItem(TABS_KEY, JSON.stringify({ version, ...state, closed: [], windowId }));
}

export function browserEnv(): TabsEnv {
  let counter = 0;
  return {
    url: () => locHref(window.location),
    historyPos: () => {
      const pos = (history.state as { precursorPos?: unknown } | null)?.precursorPos;
      return typeof pos === "number" ? pos : null;
    },
    writeUrl(url, pos, replace) {
      const state = { precursorPos: pos };
      if (replace) history.replaceState(state, "", url);
      else history.pushState(state, "", url);
    },
    session: window.sessionStorage,
    local: window.localStorage,
    reloaded: () => {
      const nav = performance.getEntriesByType?.("navigation")[0] as PerformanceNavigationTiming | undefined;
      return nav?.type === "reload" || nav?.type === "back_forward";
    },
    now: () => Date.now(),
    newId: () => `${Date.now().toString(36)}-${(counter++).toString(36)}`,
  };
}
