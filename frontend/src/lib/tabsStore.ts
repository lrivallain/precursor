import { VersionedStore } from "./externalStore";
import { createListeners, locHref, resolveLoc, type RouteSource } from "./routeSource";
import {
  activeTab,
  cycleId,
  HOME_URL,
  moveCursor,
  moveTab,
  navigate,
  setPinned,
  tabUrl,
  targetKey,
  updateTab,
  type OpenOptions,
  type Tab,
  type TabsState,
  type TabTarget,
} from "./tabs";
import {
  activateTab,
  canSplitPane,
  allTabs,
  closeOthersIn,
  closeTabIn,
  findInPane,
  focusedPane,
  focusNeighbour,
  focusPane,
  initialPanes,
  mountedPaneIds,
  moveToPane,
  newPaneSite,
  openIn,
  openToSide,
  paneOf,
  parsePanes,
  reopenClosedIn,
  setSizes,
  updatePane,
  visibleIds,
  PANES_VERSION,
  type MoveTarget,
  type Pane,
  type PanesState,
} from "./panes";
import {
  browserEnv,
  restoreSnapshotAfterReload,
  TABS_KEY,
  windowIdOf,
  writeSnapshot,
  type TabsEnv,
} from "./tabsStoreEnv";

export type { TabsEnv };
export const DEFAULT_MAX_MOUNTED = 6;

type TabListeners = ReturnType<typeof createListeners>;

/**
 * The tabs of this window, in panes side by side (lib/panes.ts and
 * lib/tabs.ts hold the logic). Each tab has its own `RouteSource`: the focused
 * pane's tab on screen also writes to the browser history, so the address bar
 * always shows it, and Back/Forward move that tab's own history. The panes
 * live in `sessionStorage` (per window, survives a reload); the last window
 * to close leaves a snapshot in `localStorage`.
 *
 * The tab-list methods (`tabs`, `active`, `open`, `cycle`...) act on the
 * focused pane; the ones taking a tab id act in that tab's pane.
 */
export class TabsStore extends VersionedStore {
  private st: PanesState;
  private mounted = new Set<string>();
  private maxMounted = DEFAULT_MAX_MOUNTED;
  /** The panes row's width in px (the layout reports it); unknown at first. */
  private rowWidth = Infinity;
  private readonly sources = new Map<string, { source: RouteSource; listeners: TabListeners }>();
  /** The browser history entry the window is on, as numbered by the app. */
  private pos: number;
  private readonly windowId: string;

  constructor(private readonly env: TabsEnv) {
    super();
    this.windowId = windowIdOf(env);
    if (env.reloaded()) restoreSnapshotAfterReload(env, this.windowId);
    const paneId = env.newId();
    const session = parsePanes(env.session.getItem(TABS_KEY), paneId);
    const snapshot = parsePanes(env.local.getItem(TABS_KEY), paneId);
    this.st = initialPanes(session, snapshot, env.url(), { tab: env.newId(), pane: paneId }, env.now());
    this.pos = env.historyPos() ?? 0;
    this.mounted = mountedPaneIds(this.st, new Set(), this.maxMounted);
    this.env.writeUrl(tabUrl(this.active()), this.pos, true);
    this.persist();
  }

  state(): PanesState {
    return this.st;
  }

  panes(): Pane[] {
    return this.st.panes;
  }

  focused(): Pane {
    return focusedPane(this.st);
  }

  /** The focused pane's tabs. */
  tabs(): Tab[] {
    return this.focused().tabs;
  }

  /** The tab on screen in the focused pane. */
  active(): Tab {
    return activeTab(this.focused());
  }

  paneOf(tabId: string): Pane | undefined {
    return paneOf(this.st, tabId);
  }

  isMounted(id: string): boolean {
    return this.mounted.has(id);
  }

  isVisible(id: string): boolean {
    return visibleIds(this.st).has(id);
  }

  setMaxMounted(max: number): void {
    if (max === this.maxMounted) return;
    this.maxMounted = max;
    this.commit(this.st);
  }

  /** The panes row's width, from the layout, for the split rules. */
  setRowWidth(width: number): void {
    if (width === this.rowWidth) return;
    this.rowWidth = width;
    this.notify();
  }

  /** Whether a pane (the focused one by default) is wide enough to halve into two panes. */
  canSplit(paneId: string = this.st.focusedId): boolean {
    return canSplitPane(this.st, paneId, this.rowWidth);
  }

  /** Whether "Open to the side" can do anything: a pane on the right, or room for one. */
  canOpenToSide(paneId: string = this.st.focusedId): boolean {
    const at = this.st.panes.findIndex((p) => p.id === paneId);
    return at >= 0 && (at < this.st.panes.length - 1 || this.canSplit(paneId));
  }

  /**
   * Always the focused tab's route, for app-wide UI outside the tabs (the
   * palette, the settings and archive panels), so no write bypasses the tabs.
   */
  readonly activeSource: RouteSource = {
    location: () => this.source(this.active().id).location(),
    navigate: (url, opts) => this.source(this.active().id).navigate(url, opts),
    subscribe: (callback) => this.subscribe(callback),
    onPop: (callback) => this.source(this.active().id).onPop(callback),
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

  /** Open `url` in a new tab of the focused pane, or activate the pane's tab already showing it. */
  open(url: string, opts: OpenOptions = {}): string {
    const prev = this.st;
    const { state, id } = openIn(prev, this.focused().id, url, this.env.newId(), this.env.now(), opts);
    this.commit(state);
    this.resyncIfMoved(prev, id);
    return id;
  }

  /**
   * "Open to the side": in the pane right of the focused one, or a new pane
   * when the focused one is wide enough to halve; focused. Null when neither.
   */
  openToSide(url: string): string | null {
    const prev = this.st;
    const ids = { tab: this.env.newId(), pane: this.env.newId() };
    const { state, id } = openToSide(prev, url, ids, this.env.now(), this.canSplit());
    if (id == null) return null;
    this.commit(state);
    this.resyncIfMoved(prev, id);
    return id;
  }

  /** `t s`: the focused tab's page, again, in the pane to the side. */
  split(): string | null {
    return this.openToSide(tabUrl(this.active()));
  }

  /** ⌘T: a new tab on the home launcher. */
  openHome(): string {
    return this.open(HOME_URL, { allowDuplicate: true });
  }

  /** Show a tab, in whatever pane it is, and focus that pane. */
  activate(id: string): void {
    if (id === this.active().id) return;
    this.commit(activateTab(this.st, id, this.env.now()));
  }

  focusPane(paneId: string): void {
    if (paneId !== this.st.focusedId) this.commit(focusPane(this.st, paneId, this.env.now()));
  }

  /** `t ←` / `t →`. */
  focusNeighbour(delta: number): void {
    this.commit(focusNeighbour(this.st, delta, this.env.now()));
  }

  close(id: string = this.active().id): void {
    this.commit(closeTabIn(this.st, id, this.env.now()));
  }

  reopenClosed(): void {
    this.commit(reopenClosedIn(this.st, this.env.now()));
  }

  closeOthers(id: string): void {
    this.commit(closeOthersIn(this.st, id, this.env.now()));
  }

  setPinned(id: string, pinned: boolean): void {
    this.inPaneOf(id, (p) => setPinned(p, id, pinned));
  }

  move(id: string, index: number): void {
    this.inPaneOf(id, (p) => moveTab(p, id, index));
  }

  /**
   * Move a tab, state and all, to another pane or to a new one beside its own
   * ("new-left" / "new-right"); focus follows it. Its workspace stays mounted.
   */
  moveToPane(tabId: string, to: MoveTarget, index?: number): void {
    const from = paneOf(this.st, tabId);
    const site = from && newPaneSite(this.st, from, to);
    if (site && !this.canSplit(site.beside)) return;
    this.commit(moveToPane(this.st, tabId, to, this.env.newId(), this.env.now(), index));
  }

  /**
   * `t ⇧←` / `t ⇧→`: move a tab to the pane on that side, or to a new pane
   * there when there is none (and its pane keeps other tabs, and one fits).
   */
  moveSide(tabId: string, delta: -1 | 1): void {
    const { left, right, alone } = this.neighbours(tabId);
    const pane = delta < 0 ? left : right;
    if (pane) this.moveToPane(tabId, pane.id);
    else if (!alone) this.moveToPane(tabId, delta < 0 ? "new-left" : "new-right");
  }

  /** The panes left and right of a tab's own, for the move commands. */
  neighbours(tabId: string): { left: Pane | undefined; right: Pane | undefined; alone: boolean } {
    const pane = paneOf(this.st, tabId);
    const at = pane ? this.st.panes.indexOf(pane) : -1;
    return { left: this.st.panes[at - 1], right: at < 0 ? undefined : this.st.panes[at + 1], alone: (pane?.tabs.length ?? 0) < 2 };
  }

  resize(sizes: number[]): void {
    this.commit(setSizes(this.st, sizes), false);
  }

  /** ⌃Tab / ⌃⇧Tab, in the focused pane. */
  cycle(delta: number): void {
    const pane = this.focused();
    if (pane.tabs.length > 1) this.activate(cycleId(pane, delta));
  }

  /** ⌘1…⌘8 pick that tab of the focused pane, ⌘9 the last one. */
  activateNumber(n: number): void {
    const tabs = this.tabs();
    const tab = n >= 9 ? tabs[tabs.length - 1] : tabs[n - 1];
    if (tab) this.activate(tab.id);
  }

  /** What a tab's workspace shows, reported while it is mounted. */
  report(id: string, title: string, target: TabTarget | null): void {
    const pane = paneOf(this.st, id);
    if (!pane) return;
    const next = updatePane(this.st, pane.id, (p) =>
      updateTab(p, id, (t) => (t.title === title && sameTarget(t.target, target) ? t : { ...t, title, target })),
    );
    if (next !== this.st) this.commit(next, false);
  }

  /**
   * A tab showing `target`, other than the focused one on screen: the focused
   * pane's first, then the other panes'. None when the focused tab shows it,
   * so callers act on it rather than switch to a copy in another pane.
   */
  findTarget(target: TabTarget): Tab | undefined {
    const activeId = this.active().id;
    if (sameTarget(this.active().target, target)) return undefined;
    const panes = [this.focused(), ...this.st.panes.filter((p) => p.id !== this.st.focusedId)];
    for (const pane of panes) {
      const tab = pane.tabs.find((t) => t.id !== activeId && sameTarget(t.target, target));
      if (tab) return tab;
    }
    return undefined;
  }

  // --- The browser ---

  /**
   * Back/Forward: move the focused tab's own history by as many entries. An
   * entry the app didn't write (`pos` null) on the focused tab's page is a
   * fragment navigation (a hash typed in the address bar, an in-page anchor),
   * not Back: the browser added an entry, so the tab records it as one (Back
   * then returns to the page without the hash, in the same tab).
   */
  onPopState(pos: number | null): void {
    const tab = this.active();
    if (pos == null && this.isFragmentOf(this.env.url(), tabUrl(tab))) {
      this.pos += 1;
      this.env.writeUrl(this.env.url(), this.pos, true);
      this.commit(this.withTab(tab.id, (t) => navigate(t, this.env.url(), false)), false);
      this.sources.get(tab.id)?.listeners.emit(true);
      return;
    }
    const delta = pos == null ? -1 : pos - this.pos;
    this.pos = pos ?? Math.max(0, this.pos - 1);
    const next = this.withTab(tab.id, (t) => moveCursor(t, delta));
    this.env.writeUrl(tabUrl(activeTab(focusedPane(next))), this.pos, true);
    if (next === this.st) return;
    this.commit(next, false);
    this.sources.get(tab.id)?.listeners.emit(true);
  }

  /** The address bar's hash (or URL) changed outside the app. */
  onExternalChange(): void {
    const url = this.env.url();
    const tab = this.active();
    if (url === tabUrl(tab)) return;
    this.commit(this.withTab(tab.id, (t) => navigate(t, url, true)), false);
    this.sources.get(tab.id)?.listeners.emit(false);
  }

  /** Leave this window's tabs for the next window opened on `/` (on `pagehide`). */
  snapshot(): void {
    writeSnapshot(this.env, this.windowId, this.st, PANES_VERSION);
  }

  private isFragmentOf(url: string, current: string): boolean {
    const page = (u: string) => u.split("#", 1)[0];
    return page(url) === page(current);
  }

  // --- Internals ---

  private tab(id: string): Tab | undefined {
    return paneOf(this.st, id)?.tabs.find((t) => t.id === id);
  }

  private withTab(id: string, fn: (tab: Tab) => Tab): PanesState {
    const pane = paneOf(this.st, id);
    return pane ? updatePane(this.st, pane.id, (p) => updateTab(p, id, fn)) : this.st;
  }

  private inPaneOf(id: string, fn: (pane: TabsState) => TabsState): void {
    const pane = paneOf(this.st, id);
    if (pane) this.commit(updatePane(this.st, pane.id, fn));
  }

  // An open tab moved to the URL asked for re-syncs from it (a hidden one
  // when it is shown, see useWorkspace). `prev` is the state before the open.
  private resyncIfMoved(prev: PanesState, id: string): void {
    const before = paneOf(prev, id)?.tabs.find((t) => t.id === id);
    if (before && tabUrl(before) !== tabUrl(this.tab(id)!)) {
      this.sources.get(id)?.listeners.emit(true);
    }
  }

  private navigateTab(id: string, url: string, replace: boolean): void {
    const before = this.tab(id);
    if (!before) return;
    this.st = this.withTab(id, (t) => navigate(t, url, replace));
    if (id === this.active().id) {
      if (!replace) this.pos += 1;
      this.env.writeUrl(url, this.pos, replace);
    }
    this.persist();
    this.notify();
    // A permalink resolved to a target another tab of its pane already shows: merge.
    if (replace && targetKey(tabUrl(before)).includes("@")) {
      const twin = findInPane(paneOf(this.st, id)!, url, id);
      if (twin) queueMicrotask(() => this.merge(id, twin.id));
    }
  }

  private merge(id: string, into: string): void {
    if (!this.tab(id) || !this.tab(into)) return;
    const wasActive = this.active().id === id;
    // The surviving tab takes the resolved URL, with its query and hash.
    const url = tabUrl(this.tab(id)!);
    let next = closeTabIn(this.st, id, this.env.now(), false);
    const moved = tabUrl(this.tab(into)!) !== url;
    this.st = next;
    if (moved) next = this.withTab(into, (t) => navigate(t, url, false));
    if (wasActive) next = activateTab(next, into, this.env.now());
    this.commit(next);
    if (moved) this.sources.get(into)?.listeners.emit(true);
  }

  private commit(next: PanesState, syncUrl = true): void {
    this.st = next;
    this.mounted = mountedPaneIds(next, this.mounted, this.maxMounted);
    const open = new Set(allTabs(next).map((t) => t.id));
    for (const id of this.sources.keys()) if (!open.has(id)) this.sources.delete(id);
    // A switch (or a closed tab, a focus change) puts the new focused tab in the address bar.
    if (syncUrl && this.env.url() !== tabUrl(this.active())) {
      this.env.writeUrl(tabUrl(this.active()), this.pos, true);
    }
    this.persist();
    this.notify();
  }

  private persist(): void {
    try {
      this.env.session.setItem(TABS_KEY, JSON.stringify({ version: PANES_VERSION, ...this.st }));
    } catch {
      // Storage full or blocked: the tabs still work, they just won't survive a reload.
    }
  }
}

function sameTarget(a: TabTarget | null, b: TabTarget | null): boolean {
  return a === b || (a != null && b != null && a.kind === b.kind && a.id === b.id);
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
