import { VersionedStore } from "./externalStore";
import { createListeners, locHref, resolveLoc, type RouteSource } from "./routeSource";
import {
  activate,
  activeTab,
  closeOthers,
  closeTab,
  cycleId,
  findByTarget,
  HOME_URL,
  initialState,
  mountedIds,
  moveCursor,
  moveTab,
  navigate,
  openTab,
  parseState,
  reopenClosed,
  setPinned,
  tabUrl,
  targetKey,
  updateTab,
  type OpenOptions,
  type Tab,
  type TabsState,
  type TabTarget,
} from "./tabs";

/** Where the store reads and writes the window: the address bar and the storages. */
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

const KEY = "precursor.tabs";
const PREVIOUS_KEY = "precursor.tabs.previous";
const WINDOW_KEY = "precursor.tabs.window";
export const DEFAULT_MAX_MOUNTED = 6;

type TabListeners = ReturnType<typeof createListeners>;

/**
 * The tabs of this window (lib/tabs.ts holds the logic). Each tab has its own
 * `RouteSource`: the active tab's writes go to the browser history as well,
 * so the address bar always shows it, and Back/Forward move the active tab's
 * own history. The list lives in `sessionStorage` (per window, survives a
 * reload); the last window to close leaves a snapshot in `localStorage`.
 */
export class TabsStore extends VersionedStore {
  private st: TabsState;
  private mounted = new Set<string>();
  private maxMounted = DEFAULT_MAX_MOUNTED;
  private readonly sources = new Map<string, { source: RouteSource; listeners: TabListeners }>();
  /** The browser history entry the window is on, as numbered by the app. */
  private pos: number;

  /** This window's id, kept across its reloads (sessionStorage). */
  private readonly windowId: string;

  constructor(private readonly env: TabsEnv) {
    super();
    this.windowId = env.session.getItem(WINDOW_KEY) ?? env.newId();
    env.session.setItem(WINDOW_KEY, this.windowId);
    if (env.reloaded()) restoreSnapshotAfterReload(env, this.windowId);
    const session = parseState(env.session.getItem(KEY));
    const snapshot = parseState(env.local.getItem(KEY));
    this.st = initialState(session, snapshot, env.url(), env.newId(), env.now());
    this.pos = env.historyPos() ?? 0;
    this.mounted = mountedIds(this.st, new Set(), this.maxMounted);
    this.env.writeUrl(tabUrl(this.active()), this.pos, true);
    this.persist();
  }

  state(): TabsState {
    return this.st;
  }

  tabs(): Tab[] {
    return this.st.tabs;
  }

  active(): Tab {
    return activeTab(this.st);
  }

  isMounted(id: string): boolean {
    return this.mounted.has(id);
  }

  setMaxMounted(max: number): void {
    if (max === this.maxMounted) return;
    this.maxMounted = max;
    this.commit(this.st);
  }

  /**
   * Always the active tab's route, for app-wide UI outside the tabs (the
   * palette, the settings and archive panels), so no write bypasses the tabs.
   */
  readonly activeSource: RouteSource = {
    location: () => this.source(this.st.activeId).location(),
    navigate: (url, opts) => this.source(this.st.activeId).navigate(url, opts),
    subscribe: (callback) => this.subscribe(callback),
    onPop: (callback) => this.source(this.st.activeId).onPop(callback),
  };

  /** The route source of a tab, stable for the tab's life. */
  source(id: string): RouteSource {
    let entry = this.sources.get(id);
    if (!entry) {
      const listeners = createListeners();
      const tabLoc = () => resolveLoc(tabUrl(this.tab(id) ?? this.active()));
      const source: RouteSource = {
        location: tabLoc,
        navigate: (url, { replace = false, resync = false } = {}) => {
          this.navigateTab(id, locHref(resolveLoc(url, tabLoc())), replace);
          listeners.emit(resync);
        },
        subscribe: listeners.subscribe,
        onPop: listeners.onPop,
      };
      entry = { source, listeners };
      this.sources.set(id, entry);
    }
    return entry.source;
  }

  // --- Actions ---

  /** Open `url` in a new tab, or activate the tab already showing it. */
  open(url: string, opts: OpenOptions = {}): string {
    const before = this.tab(findByTarget(this.st, url)?.id ?? "");
    const { state, id } = openTab(this.st, url, this.env.newId(), this.env.now(), opts);
    this.commit(state);
    // An open tab moved to the URL asked for re-syncs from it (a hidden one
    // when it is shown, see useWorkspace).
    if (before && before.id === id && tabUrl(before) !== tabUrl(this.tab(id)!)) {
      this.sources.get(id)?.listeners.emit(true);
    }
    return id;
  }

  /** ⌘T: a new tab on the home launcher. */
  openHome(): string {
    return this.open(HOME_URL, { allowDuplicate: true });
  }

  activate(id: string): void {
    if (id === this.st.activeId) return;
    this.commit(activate(this.st, id, this.env.now()));
  }

  close(id: string = this.st.activeId): void {
    this.commit(closeTab(this.st, id, this.env.now()));
    this.sources.delete(id);
  }

  reopenClosed(): void {
    this.commit(reopenClosed(this.st, this.env.now()));
  }

  closeOthers(id: string): void {
    const next = closeOthers(this.st, id, this.env.now());
    for (const tab of this.st.tabs) if (!next.tabs.includes(tab)) this.sources.delete(tab.id);
    this.commit(next);
  }

  setPinned(id: string, pinned: boolean): void {
    this.commit(setPinned(this.st, id, pinned));
  }

  move(id: string, index: number): void {
    this.commit(moveTab(this.st, id, index));
  }

  /** ⌃Tab / ⌃⇧Tab. */
  cycle(delta: number): void {
    if (this.st.tabs.length > 1) this.activate(cycleId(this.st, delta));
  }

  /** ⌘1…⌘8 pick that tab, ⌘9 the last one. */
  activateNumber(n: number): void {
    const tabs = this.st.tabs;
    const tab = n >= 9 ? tabs[tabs.length - 1] : tabs[n - 1];
    if (tab) this.activate(tab.id);
  }

  /** What a tab's workspace shows, reported while it is on screen. */
  report(id: string, title: string, target: TabTarget | null): void {
    const next = updateTab(this.st, id, (t) =>
      t.title === title && sameTarget(t.target, target) ? t : { ...t, title, target },
    );
    if (next !== this.st) this.commit(next, false);
  }

  /** The tab, other than the active one, whose workspace shows `target`. */
  findTarget(target: TabTarget): Tab | undefined {
    return this.st.tabs.find((t) => t.id !== this.st.activeId && sameTarget(t.target, target));
  }

  // --- The browser ---

  /**
   * Back/Forward: move the active tab's own history by as many entries. An
   * entry the app didn't write (`pos` null) on the active tab's page is a
   * fragment navigation (a hash typed in the address bar, an in-page anchor),
   * not Back: the browser added an entry, so the tab records it as one (Back
   * then returns to the page without the hash, in the same tab).
   */
  onPopState(pos: number | null): void {
    if (pos == null && this.isFragmentOf(this.env.url(), tabUrl(this.active()))) {
      this.pos += 1;
      const tab = this.active();
      this.env.writeUrl(this.env.url(), this.pos, true);
      this.commit(updateTab(this.st, tab.id, (t) => navigate(t, this.env.url(), false)), false);
      this.sources.get(tab.id)?.listeners.emit(true);
      return;
    }
    const delta = pos == null ? -1 : pos - this.pos;
    this.pos = pos ?? Math.max(0, this.pos - 1);
    const tab = this.active();
    const next = updateTab(this.st, tab.id, (t) => moveCursor(t, delta));
    this.env.writeUrl(tabUrl(activeTab(next)), this.pos, true);
    if (next === this.st) return;
    this.commit(next, false);
    this.sources.get(tab.id)?.listeners.emit(true);
  }

  /** The address bar's hash (or URL) changed outside the app. */
  onExternalChange(): void {
    const url = this.env.url();
    const tab = this.active();
    if (url === tabUrl(tab)) return;
    this.commit(updateTab(this.st, tab.id, (t) => navigate(t, url, true)), false);
    this.sources.get(tab.id)?.listeners.emit(false);
  }

  /**
   * Leave this window's tabs for the next window opened on `/`. Written on
   * every `pagehide`, so a reload writes it too: the reloaded window undoes
   * its own write on load (`restoreSnapshotAfterReload`), so the snapshot is
   * the last window actually closed.
   */
  snapshot(): void {
    const previous = this.env.local.getItem(KEY);
    if (previous && snapshotWindow(previous) !== this.windowId) this.env.local.setItem(PREVIOUS_KEY, previous);
    this.env.local.setItem(KEY, JSON.stringify({ ...this.st, closed: [], windowId: this.windowId }));
  }

  private isFragmentOf(url: string, current: string): boolean {
    const page = (u: string) => u.split("#", 1)[0];
    return page(url) === page(current);
  }

  // --- Internals ---

  private tab(id: string): Tab | undefined {
    return this.st.tabs.find((t) => t.id === id);
  }

  private navigateTab(id: string, url: string, replace: boolean): void {
    const before = this.tab(id);
    if (!before) return;
    this.st = updateTab(this.st, id, (t) => navigate(t, url, replace));
    if (id === this.st.activeId) {
      if (!replace) this.pos += 1;
      this.env.writeUrl(url, this.pos, replace);
    }
    this.persist();
    this.notify();
    // A permalink resolved to a target another tab already shows: merge.
    if (replace && targetKey(tabUrl(before)).includes("@")) {
      const twin = findByTarget(this.st, url, id);
      if (twin) queueMicrotask(() => this.merge(id, twin.id));
    }
  }

  private merge(id: string, into: string): void {
    if (!this.tab(id) || !this.tab(into)) return;
    const wasActive = this.st.activeId === id;
    // The surviving tab takes the resolved URL, with its query and hash.
    const url = tabUrl(this.tab(id)!);
    let next = closeTab(this.st, id, this.env.now(), false);
    const moved = tabUrl(this.tab(into)!) !== url;
    if (moved) next = updateTab(next, into, (t) => navigate(t, url, false));
    if (wasActive) next = activate(next, into, this.env.now());
    this.sources.delete(id);
    this.commit(next);
    if (moved) this.sources.get(into)?.listeners.emit(true);
  }

  private commit(next: TabsState, syncUrl = true): void {
    this.st = next;
    this.mounted = mountedIds(next, this.mounted, this.maxMounted);
    // A switch (or a closed tab) puts the new active tab in the address bar.
    if (syncUrl && this.env.url() !== tabUrl(this.active())) {
      this.env.writeUrl(tabUrl(this.active()), this.pos, true);
    }
    this.persist();
    this.notify();
  }

  private persist(): void {
    try {
      this.env.session.setItem(KEY, JSON.stringify(this.st));
    } catch {
      // Storage full or blocked: the tabs still work, they just won't survive a reload.
    }
  }
}

function snapshotWindow(raw: string): string | null {
  try {
    return (JSON.parse(raw) as { windowId?: string }).windowId ?? null;
  } catch {
    return null;
  }
}

// A reload's `pagehide` overwrote the snapshot with this window's own tabs: put
// back the one it replaced (the last window that really closed).
function restoreSnapshotAfterReload(env: TabsEnv, windowId: string): void {
  const current = env.local.getItem(KEY);
  if (!current || snapshotWindow(current) !== windowId) return;
  const previous = env.local.getItem(PREVIOUS_KEY);
  if (previous) env.local.setItem(KEY, previous);
  else env.local.removeItem(KEY);
}

function sameTarget(a: TabTarget | null, b: TabTarget | null): boolean {
  return a === b || (a != null && b != null && a.kind === b.kind && a.id === b.id);
}

function browserEnv(): TabsEnv {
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

let instance: TabsStore | null = null;

/** The window's tabs, created on first use. */
export function getTabsStore(): TabsStore {
  instance ??= new TabsStore(browserEnv());
  return instance;
}

/** The window's tabs if the app has created them (null outside the app, e.g. in tests). */
export function existingTabsStore(): TabsStore | null {
  return instance;
}
