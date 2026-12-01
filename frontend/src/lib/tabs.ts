// The in-app tabs of one window, as plain data. Every function here is pure:
// it takes a state and returns the next one, so `tabsStore` (lib/tabsStore.ts)
// only adds persistence, the browser history and the mounted set on top.

/** What a tab shows, reported by its workspace while it is on screen (status dots). */
export interface TabTarget {
  kind: "topic" | "chat" | "agent" | "workflow";
  id: number;
}

export interface Tab {
  id: string;
  /** The tab's own Back/Forward stack of in-app URLs, oldest first. */
  history: string[];
  cursor: number;
  pinned: boolean;
  /** When the tab was last active (ms); the discard order is the oldest first. */
  lastActiveAt: number;
  /** The title its workspace last reported; null until it has been on screen. */
  title: string | null;
  target: TabTarget | null;
}

export interface TabsState {
  tabs: Tab[];
  activeId: string;
  /** Closed tabs, most recent last, for "Reopen closed tab". */
  closed: Tab[];
}

export const HOME_URL = "/";
const MAX_HISTORY = 50;
const MAX_CLOSED = 20;

export function tabUrl(tab: Tab): string {
  return tab.history[tab.cursor] ?? HOME_URL;
}

export function newTab(id: string, url: string, now: number): Tab {
  return { id, history: [url], cursor: 0, pinned: false, lastActiveAt: now, title: null, target: null };
}

export function activeTab(state: TabsState): Tab {
  return state.tabs.find((t) => t.id === state.activeId) ?? state.tabs[0];
}

function splitUrl(url: string): string[] {
  const path = url.split(/[?#]/, 1)[0];
  return path.split("/").filter(Boolean).map((seg) => {
    try {
      return decodeURIComponent(seg);
    } catch {
      return seg;
    }
  });
}

/**
 * The identity of what a URL shows, so two URLs of one target match one tab.
 * A permalink (`/t/<uuid>`, `/topics/id/<uuid>`) and the readable path of the
 * same topic only match once the tab has rewritten its URL to the readable
 * form; `tabsStore` checks again then and merges the duplicate.
 */
export function targetKey(url: string): string {
  const segs = splitUrl(url);
  if (segs.length === 0) return "home";
  const [root, second, third] = segs;
  if (root === "t" && second) return `topic@${second}`;
  if (root === "topics" && second === "id" && third) return `topic@${third}`;
  // Topic slugs are globally unique: the collection and ancestors don't matter.
  if (root === "topics" && segs.length > 2) return `topic/${segs[segs.length - 1]}`;
  if (root === "chats" && second === "id" && third) return `chat@${third}`;
  // A workflow's run segment is a view of the same workflow.
  if (root === "workflows" && second) return `workflows/${second}`;
  return segs.join("/");
}

/** The tab already showing the target of `url`, other than `exceptId`. */
export function findByTarget(state: TabsState, url: string, exceptId?: string): Tab | undefined {
  const key = targetKey(url);
  return state.tabs.find((t) => t.id !== exceptId && targetKey(tabUrl(t)) === key);
}

export function activate(state: TabsState, id: string, now: number): TabsState {
  if (!state.tabs.some((t) => t.id === id)) return state;
  return {
    ...state,
    activeId: id,
    tabs: state.tabs.map((t) => (t.id === id ? { ...t, lastActiveAt: now } : t)),
  };
}

export interface OpenOptions {
  /** Leave the current tab active (⌘-click, middle-click). */
  background?: boolean;
  /** Open a new tab even when one already shows this target (⌘T on home). */
  allowDuplicate?: boolean;
}

/**
 * Open `url` in a new tab right after the active one, or bring up the tab
 * already showing its target, moved to the URL asked for (another run of a
 * workflow, a `#message=` link). Returns the next state and the tab's id.
 */
export function openTab(
  state: TabsState,
  url: string,
  id: string,
  now: number,
  opts: OpenOptions = {},
): { state: TabsState; id: string } {
  const existing = opts.allowDuplicate ? undefined : findByTarget(state, url);
  if (existing) {
    const moved = tabUrl(existing) === url ? state : updateTab(state, existing.id, (t) => navigate(t, url, false));
    return { state: opts.background ? moved : activate(moved, existing.id, now), id: existing.id };
  }
  // A background tab is the oldest of the mounted ones until first shown.
  const tab = newTab(id, url, opts.background ? 0 : now);
  const at = state.tabs.findIndex((t) => t.id === state.activeId) + 1;
  const tabs = [...state.tabs.slice(0, at), tab, ...state.tabs.slice(at)];
  return { state: { ...state, tabs, activeId: opts.background ? state.activeId : id }, id };
}

/**
 * Close a tab. The tab to its right becomes active (its left one at the end).
 * The last tab is never closed: it goes back to the home launcher instead.
 * `remember: false` drops it without offering it to "Reopen closed tab".
 */
export function closeTab(state: TabsState, id: string, now: number, remember = true): TabsState {
  const index = state.tabs.findIndex((t) => t.id === id);
  if (index < 0) return state;
  const tab = state.tabs[index];
  const closed = remember ? [...state.closed, tab].slice(-MAX_CLOSED) : state.closed;
  if (state.tabs.length === 1) {
    // A new tab with a fresh history: Back must not bring the closed tab's
    // pages back, and "Reopen closed tab" must not find its id still open.
    const home = newTab(`${tab.id}~${now}`, HOME_URL, now);
    return { ...state, tabs: [home], activeId: home.id, closed };
  }
  const tabs = state.tabs.filter((t) => t.id !== id);
  let next: TabsState = { ...state, tabs, closed };
  if (state.activeId === id) next = activate(next, (tabs[index] ?? tabs[index - 1]).id, now);
  return next;
}

/** Bring back the last closed tab, active, where the active one is. */
export function reopenClosed(state: TabsState, now: number): TabsState {
  const tab = state.closed[state.closed.length - 1];
  if (!tab) return state;
  const closed = state.closed.slice(0, -1);
  if (state.tabs.some((t) => t.id === tab.id)) return { ...state, closed };
  const at = state.tabs.findIndex((t) => t.id === state.activeId) + 1;
  const tabs = [...state.tabs.slice(0, at), tab, ...state.tabs.slice(at)];
  return activate({ ...state, tabs, closed }, tab.id, now);
}

/** Close every tab but `id` and the pinned ones. */
export function closeOthers(state: TabsState, id: string, now: number): TabsState {
  const dropped = state.tabs.filter((t) => t.id !== id && !t.pinned);
  const tabs = state.tabs.filter((t) => t.id === id || t.pinned);
  return activate({ ...state, tabs, closed: [...state.closed, ...dropped].slice(-MAX_CLOSED) }, id, now);
}

/** Pin or unpin a tab. Pinned tabs sit first and are never discarded. */
export function setPinned(state: TabsState, id: string, pinned: boolean): TabsState {
  const tabs = state.tabs.map((t) => (t.id === id ? { ...t, pinned } : t));
  // A stable sort keeps the order within each group.
  return { ...state, tabs: [...tabs].sort((a, b) => Number(b.pinned) - Number(a.pinned)) };
}

/** Move a tab to `index`, kept within its group (pinned or not). */
export function moveTab(state: TabsState, id: string, index: number): TabsState {
  const from = state.tabs.findIndex((t) => t.id === id);
  if (from < 0) return state;
  const tab = state.tabs[from];
  const rest = state.tabs.filter((t) => t.id !== id);
  const pinnedCount = rest.filter((t) => t.pinned).length;
  const lo = tab.pinned ? 0 : pinnedCount;
  const hi = tab.pinned ? pinnedCount : rest.length;
  const to = Math.max(lo, Math.min(index, hi));
  return { ...state, tabs: [...rest.slice(0, to), tab, ...rest.slice(to)] };
}

/** The tab `delta` places from the active one, wrapping around (⌃Tab). */
export function cycleId(state: TabsState, delta: number): string {
  const n = state.tabs.length;
  const at = state.tabs.findIndex((t) => t.id === state.activeId);
  return state.tabs[(((at + delta) % n) + n) % n].id;
}

/** Push (or replace) `url` on a tab's own history; Forward entries are dropped on push. */
export function navigate(tab: Tab, url: string, replace: boolean): Tab {
  if (replace) {
    const history = [...tab.history];
    history[tab.cursor] = url;
    return { ...tab, history };
  }
  const history = [...tab.history.slice(0, tab.cursor + 1), url].slice(-MAX_HISTORY);
  return { ...tab, history, cursor: history.length - 1 };
}

/** Move a tab's history cursor by `delta`, clamped to its stack. */
export function moveCursor(tab: Tab, delta: number): Tab {
  const cursor = Math.max(0, Math.min(tab.cursor + delta, tab.history.length - 1));
  return cursor === tab.cursor ? tab : { ...tab, cursor };
}

export function updateTab(state: TabsState, id: string, fn: (tab: Tab) => Tab): TabsState {
  let changed = false;
  const tabs = state.tabs.map((t) => {
    if (t.id !== id) return t;
    const next = fn(t);
    changed ||= next !== t;
    return next;
  });
  return changed ? { ...state, tabs } : state;
}

/**
 * The tabs to keep mounted: the ones already mounted plus the active one, then
 * the least recently active dropped until at most `max` remain. The active tab
 * and pinned tabs are never dropped. A tab that was never shown is not mounted.
 */
export function mountedIds(state: TabsState, mounted: ReadonlySet<string>, max: number): Set<string> {
  return keepMounted(state.tabs, new Set([state.activeId]), mounted, max);
}

/**
 * `mountedIds` over any tabs: the `shown` ones (on screen) are always kept,
 * never counted out, and pinned tabs are never dropped either.
 */
export function keepMounted(
  tabs: Tab[],
  shown: ReadonlySet<string>,
  mounted: ReadonlySet<string>,
  max: number,
): Set<string> {
  const live = tabs.filter((t) => shown.has(t.id) || mounted.has(t.id));
  const keep = new Set(live.map((t) => t.id));
  const droppable = live.filter((t) => !shown.has(t.id) && !t.pinned).sort((a, b) => a.lastActiveAt - b.lastActiveAt);
  for (const tab of droppable) {
    if (keep.size <= Math.max(1, max)) break;
    keep.delete(tab.id);
  }
  return keep;
}

function isTab(value: unknown): value is Tab {
  const t = value as Tab;
  return (
    typeof t?.id === "string" &&
    Array.isArray(t.history) &&
    t.history.length > 0 &&
    t.history.every((u) => typeof u === "string" && u.startsWith("/")) &&
    Number.isInteger(t.cursor)
  );
}

/** The well-formed tabs of a persisted list, repaired; anything else is dropped. */
export function normalizeTabs(list: unknown): Tab[] {
  return (Array.isArray(list) ? list : []).filter(isTab).map((t) => ({
    ...t,
    cursor: Math.max(0, Math.min(t.cursor, t.history.length - 1)),
    pinned: !!t.pinned,
    lastActiveAt: Number(t.lastActiveAt) || 0,
    title: typeof t.title === "string" ? t.title : null,
    target: t.target ?? null,
  }));
}

/** A persisted single tab list, already parsed from JSON; null when it holds no tab. */
export function normalizeState(data: Partial<TabsState> | null | undefined): TabsState | null {
  const tabs = normalizeTabs(data?.tabs);
  if (tabs.length === 0) return null;
  const closed = (Array.isArray(data?.closed) ? data.closed : []).filter(isTab);
  const activeId = tabs.some((t) => t.id === data?.activeId) ? data!.activeId! : tabs[0].id;
  return { tabs, activeId, closed };
}

/** Read a persisted state back; anything malformed reads as null. */
export function parseState(raw: string | null): TabsState | null {
  if (!raw) return null;
  try {
    return normalizeState(JSON.parse(raw) as Partial<TabsState>);
  } catch {
    return null;
  }
}

/**
 * The tabs a window starts with. A reload finds its own tabs in `session` and
 * lands on the one showing the incoming URL (or opens it). A new window on `/`
 * restores the last closed window's `snapshot`; a new window on a deep link
 * starts with that tab only.
 */
export function initialState(
  session: TabsState | null,
  snapshot: TabsState | null,
  url: string,
  id: string,
  now: number,
): TabsState {
  if (session) {
    if (tabUrl(activeTab(session)) === url) return activate(session, session.activeId, now);
    return openTab(session, url, id, now).state;
  }
  if (snapshot && targetKey(url) === "home") {
    const home = findByTarget(snapshot, url);
    const base = { ...snapshot, closed: [] };
    return home ? activate(base, home.id, now) : openTab(base, url, id, now).state;
  }
  return { tabs: [newTab(id, url, now)], activeId: id, closed: [] };
}
