// The panes of one window, side by side, each with its own tabs (VS Code
// editor groups). Pure, like lib/tabs.ts, which holds the logic of one pane's
// tab list: every function here takes a state and returns the next one.

import {
  activate,
  closeOthers,
  closeTab,
  keepMounted,
  moveTab,
  newTab,
  normalizeState,
  normalizeTabs,
  openTab,
  reopenClosed,
  tabUrl,
  targetKey,
  type OpenOptions,
  type Tab,
  type TabsState,
} from "./tabs";

/** One pane: a tab list of its own. Its `closed` stays empty: closed tabs go to the window's stack. */
export interface Pane extends TabsState {
  id: string;
  /** Its share of the width, relative to the other panes. */
  size: number;
}

/** A closed tab and the pane it was in, so "Reopen closed tab" puts it back there. */
export interface ClosedTab extends Tab {
  paneId: string;
}

export interface PanesState {
  /** Left to right; never empty. */
  panes: Pane[];
  /** The pane the keyboard, the address bar and the window title follow. */
  focusedId: string;
  /** Closed tabs, most recent last. */
  closed: ClosedTab[];
}

/** No pane gets narrower than this; it also caps how many panes fit. */
export const MIN_PANE_PX = 360;
const MAX_CLOSED = 20;

export function newPane(id: string, tab: Tab, size = 1): Pane {
  return { id, tabs: [tab], activeId: tab.id, closed: [], size };
}

export function singlePane(paneId: string, state: TabsState): PanesState {
  const pane: Pane = { ...state, id: paneId, size: 1, closed: [] };
  return { panes: [pane], focusedId: paneId, closed: state.closed.map((t) => ({ ...t, paneId })) };
}

export function focusedPane(st: PanesState): Pane {
  return st.panes.find((p) => p.id === st.focusedId) ?? st.panes[0];
}

export function paneOf(st: PanesState, tabId: string): Pane | undefined {
  return st.panes.find((p) => p.tabs.some((t) => t.id === tabId));
}

/** The tab each pane shows: what is on screen. */
export function visibleIds(st: PanesState): Set<string> {
  return new Set(st.panes.map((p) => p.activeId));
}

export function allTabs(st: PanesState): Tab[] {
  return st.panes.flatMap((p) => p.tabs);
}

/**
 * Run a tab-list step on one pane. Tabs it closes move to the window's stack,
 * remembering the pane.
 */
export function updatePane(st: PanesState, paneId: string, fn: (pane: TabsState) => TabsState): PanesState {
  const pane = st.panes.find((p) => p.id === paneId);
  if (!pane) return st;
  const next = fn(pane);
  if (next === pane) return st;
  const closed = next.closed.map((t) => ({ ...t, paneId }));
  return {
    ...st,
    panes: st.panes.map((p) => (p.id === paneId ? { ...p, ...next, closed: [] } : p)),
    closed: closed.length ? [...st.closed, ...closed].slice(-MAX_CLOSED) : st.closed,
  };
}

/** Focus a pane; its tab on screen counts as just used. */
export function focusPane(st: PanesState, paneId: string, now: number): PanesState {
  const pane = st.panes.find((p) => p.id === paneId);
  if (!pane) return st;
  const touched = updatePane(st, paneId, (p) => activate(p, p.activeId, now));
  return touched.focusedId === paneId ? touched : { ...touched, focusedId: paneId };
}

/** Show a tab, in whatever pane it is, and focus that pane. */
export function activateTab(st: PanesState, tabId: string, now: number): PanesState {
  const pane = paneOf(st, tabId);
  if (!pane) return st;
  return focusPane(updatePane(st, pane.id, (p) => activate(p, tabId, now)), pane.id, now);
}

/** Open `url` in a pane (or bring up the pane's tab already on it); focuses the pane unless in the background. */
export function openIn(
  st: PanesState,
  paneId: string,
  url: string,
  id: string,
  now: number,
  opts: OpenOptions = {},
): { state: PanesState; id: string } {
  let tabId = id;
  const next = updatePane(st, paneId, (p) => {
    const opened = openTab(p, url, id, now, opts);
    tabId = opened.id;
    return opened.state;
  });
  return { state: opts.background ? next : focusPane(next, paneId, now), id: tabId };
}

/**
 * Open `url` in the pane right of the focused one, or in a new pane there
 * when there is none and `canSplit` (the focused pane is wide enough to
 * halve, `canSplitPane`), and focus it. Otherwise nothing happens: the id is
 * null. `ids.pane` names the pane if one is created.
 */
export function openToSide(
  st: PanesState,
  url: string,
  ids: { tab: string; pane: string },
  now: number,
  canSplit = true,
): { state: PanesState; id: string | null } {
  const at = st.panes.findIndex((p) => p.id === st.focusedId);
  const right = st.panes[at + 1];
  if (right) return openIn(st, right.id, url, ids.tab, now);
  if (!canSplit) return { state: st, id: null };
  const focused = st.panes[at];
  // The new pane takes half of the focused one's width.
  const half = focused.size / 2;
  const pane = newPane(ids.pane, newTab(ids.tab, url, now), half);
  const panes = st.panes.map((p) => (p.id === focused.id ? { ...p, size: half } : p));
  panes.splice(at + 1, 0, pane);
  return { state: { ...st, panes, focusedId: pane.id }, id: ids.tab };
}

/**
 * Close a tab. The last tab of a pane closes the pane, whose width goes to its
 * left neighbour (its right one for the first pane); the last tab of the last
 * pane goes back to the home launcher (lib/tabs.ts).
 */
export function closeTabIn(st: PanesState, tabId: string, now: number, remember = true): PanesState {
  const pane = paneOf(st, tabId);
  if (!pane) return st;
  if (pane.tabs.length > 1 || st.panes.length === 1) {
    return updatePane(st, pane.id, (p) => closeTab(p, tabId, now, remember));
  }
  const at = st.panes.indexOf(pane);
  const heir = st.panes[at - 1] ?? st.panes[at + 1];
  const panes = st.panes
    .filter((p) => p !== pane)
    .map((p) => (p === heir ? { ...p, size: p.size + pane.size } : p));
  const closed = remember ? [...st.closed, { ...pane.tabs[0], paneId: pane.id }].slice(-MAX_CLOSED) : st.closed;
  const next = { ...st, panes, closed };
  return st.focusedId === pane.id ? focusPane(next, heir.id, now) : next;
}

/**
 * Where a tab moves: an open pane, a new pane beside the tab's own
 * ("new-left" / "new-right"), or a new pane at the left or right edge of the
 * row ("edge-left" / "edge-right", a tab dropped on the main area's edge).
 */
export type MoveTarget = string | "new-left" | "new-right" | "edge-left" | "edge-right";

/**
 * The pane a new pane opens beside, and on which side, for a "new-*" or
 * "edge-*" move of a tab out of `from`; null for a move to an open pane, or
 * for a move that would leave things as they are (a pane's only tab beside itself).
 */
export function newPaneSite(st: PanesState, from: Pane, to: MoveTarget): { beside: string; right: boolean } | null {
  const edge = to === "edge-left" || to === "edge-right";
  if (!edge && to !== "new-left" && to !== "new-right") return null;
  const right = to === "new-right" || to === "edge-right";
  const beside = edge ? st.panes[right ? st.panes.length - 1 : 0].id : from.id;
  return beside === from.id && from.tabs.length === 1 ? null : { beside, right };
}

// Take a tab out of its pane; the tab beside it comes up if it was on screen.
// A pane left empty closes, its width going to its neighbour.
function detach(st: PanesState, pane: Pane, tabId: string): PanesState {
  if (pane.tabs.length === 1) {
    const at = st.panes.indexOf(pane);
    const heir = st.panes[at - 1] ?? st.panes[at + 1];
    const panes = st.panes.filter((p) => p !== pane).map((p) => (p === heir ? { ...p, size: p.size + pane.size } : p));
    return { ...st, panes, focusedId: st.focusedId === pane.id ? heir.id : st.focusedId };
  }
  const index = pane.tabs.findIndex((t) => t.id === tabId);
  const tabs = pane.tabs.filter((t) => t.id !== tabId);
  const activeId = pane.activeId === tabId ? (tabs[index] ?? tabs[index - 1]).id : pane.activeId;
  return { ...st, panes: st.panes.map((p) => (p === pane ? { ...p, tabs, activeId } : p)) };
}

/**
 * Move a tab, as it is (id, history, pinned), to another pane at `index`
 * (default: after that pane's tab on screen), or to a new pane left or right
 * of its own or at an edge of the row (`newPaneId`). It comes up there, focused. A pane left empty
 * closes. The destination may already show the same target: copies are allowed.
 */
export function moveToPane(
  st: PanesState,
  tabId: string,
  to: MoveTarget,
  newPaneId: string,
  now: number,
  index?: number,
): PanesState {
  const from = paneOf(st, tabId);
  const tab = from?.tabs.find((t) => t.id === tabId);
  if (!from || !tab) return st;
  if (to === from.id) return index == null ? st : updatePane(st, from.id, (p) => moveTab(p, tabId, index));
  const site = newPaneSite(st, from, to);
  if (!site && !st.panes.some((p) => p.id === to)) return st;
  let next = detach(st, from, tabId);
  if (site) {
    // Halves the pane it opens beside (after `from` gave up its width, if it closed).
    const half = next.panes.find((p) => p.id === site.beside)!.size / 2;
    const panes = next.panes.map((p) => (p.id === site.beside ? { ...p, size: half } : p));
    panes.splice(panes.findIndex((p) => p.id === site.beside) + (site.right ? 1 : 0), 0, newPane(newPaneId, tab, half));
    next = { ...next, panes };
    return focusPane(next, newPaneId, now);
  }
  next = updatePane(next, to, (p) => {
    const at = index ?? p.tabs.findIndex((t) => t.id === p.activeId) + 1;
    return activate(moveTab({ ...p, tabs: [...p.tabs, tab] }, tabId, at), tabId, now);
  });
  return focusPane(next, to, now);
}

/** Close the panes's other unpinned tabs. */
export function closeOthersIn(st: PanesState, tabId: string, now: number): PanesState {
  const pane = paneOf(st, tabId);
  return pane ? focusPane(updatePane(st, pane.id, (p) => closeOthers(p, tabId, now)), pane.id, now) : st;
}

/** Bring back the last closed tab, in its pane if that pane is still open, else in the focused one. */
export function reopenClosedIn(st: PanesState, now: number): PanesState {
  const tab = st.closed[st.closed.length - 1];
  if (!tab) return st;
  const rest = { ...st, closed: st.closed.slice(0, -1) };
  if (allTabs(st).some((t) => t.id === tab.id)) return rest;
  const paneId = st.panes.some((p) => p.id === tab.paneId) ? tab.paneId : st.focusedId;
  const next = updatePane(rest, paneId, (p) => reopenClosed({ ...p, closed: [withoutHint(tab)] }, now));
  return focusPane(next, paneId, now);
}

function withoutHint(tab: ClosedTab): Tab {
  const plain: Partial<ClosedTab> = { ...tab };
  delete plain.paneId;
  return plain as Tab;
}

/** Focus the pane `delta` places away (no wrap-around). */
export function focusNeighbour(st: PanesState, delta: number, now: number): PanesState {
  const at = st.panes.findIndex((p) => p.id === st.focusedId);
  const to = st.panes[Math.max(0, Math.min(at + delta, st.panes.length - 1))];
  return to.id === st.focusedId ? st : focusPane(st, to.id, now);
}

/** A pane's width in px, out of a row `rowWidth` px wide. */
export function paneWidth(st: PanesState, paneId: string, rowWidth: number): number {
  const total = st.panes.reduce((n, p) => n + p.size, 0);
  const pane = st.panes.find((p) => p.id === paneId);
  return pane && total > 0 ? (pane.size / total) * rowWidth : 0;
}

/** Whether a pane can be halved into two of at least `MIN_PANE_PX`. */
export function canSplitPane(st: PanesState, paneId: string, rowWidth: number): boolean {
  return paneWidth(st, paneId, rowWidth) / 2 >= MIN_PANE_PX;
}

/**
 * The sizes after dragging the handle right of pane `i` by `dx` px, out of a
 * row `width` px wide: the two panes around it trade width, neither going
 * under `MIN_PANE_PX` (or under what it has, when already narrower).
 */
export function dragSizes(sizes: number[], i: number, dx: number, width: number): number[] {
  const total = sizes.reduce((a, b) => a + b, 0);
  if (i < 0 || i + 1 >= sizes.length || width <= 0 || total <= 0) return sizes;
  const px = (s: number) => (s / total) * width;
  const [left, right] = [px(sizes[i]), px(sizes[i + 1])];
  const lo = -Math.max(0, left - MIN_PANE_PX);
  const hi = Math.max(0, right - MIN_PANE_PX);
  const d = Math.max(lo, Math.min(dx, hi));
  if (d === 0) return sizes;
  const next = [...sizes];
  next[i] = ((left + d) / width) * total;
  next[i + 1] = ((right - d) / width) * total;
  return next;
}

export function setSizes(st: PanesState, sizes: number[]): PanesState {
  if (sizes.length !== st.panes.length) return st;
  return { ...st, panes: st.panes.map((p, i) => ({ ...p, size: sizes[i] > 0 ? sizes[i] : p.size })) };
}

/**
 * The tabs to keep mounted: the visible ones always, plus the ones already
 * mounted, the least recently active dropped until at most `max` remain.
 * Pinned tabs are never dropped. A tab that was never shown is not mounted.
 */
export function mountedPaneIds(st: PanesState, mounted: ReadonlySet<string>, max: number): Set<string> {
  return keepMounted(allTabs(st), visibleIds(st), mounted, max);
}

/** The tab already showing `url`'s target in a pane, other than `exceptId`. */
export function findInPane(pane: TabsState, url: string, exceptId?: string): Tab | undefined {
  const key = targetKey(url);
  return pane.tabs.find((t) => t.id !== exceptId && targetKey(tabUrl(t)) === key);
}

/** The persisted format: 2 has panes; a list without `version` is the single tab list of before. */
export const PANES_VERSION = 2;

type PersistedPanes = Partial<PanesState> & Partial<TabsState> & { version?: number };

/**
 * Read a persisted state back: the panes, or a single tab list saved before
 * panes existed (one pane, id `paneId`). Anything malformed reads as null.
 * A tab id met twice keeps its first pane only.
 */
export function parsePanes(raw: string | null, paneId: string): PanesState | null {
  if (!raw) return null;
  let data: PersistedPanes;
  try {
    data = JSON.parse(raw) as PersistedPanes;
  } catch {
    return null;
  }
  if (!Array.isArray(data?.panes)) {
    const legacy = normalizeState(data);
    return legacy ? singlePane(paneId, legacy) : null;
  }
  const panes = parsePaneList(data.panes as Partial<Pane>[]);
  if (panes.length === 0) return null;
  const focusedId = panes.some((p) => p.id === data.focusedId) ? data.focusedId! : panes[0].id;
  // Each closed tab with its own pane hint (malformed entries are dropped).
  const closed = (Array.isArray(data.closed) ? (data.closed as Partial<ClosedTab>[]) : []).flatMap((raw) =>
    normalizeTabs([raw]).map((t) => ({ ...t, paneId: typeof raw.paneId === "string" ? raw.paneId : focusedId })),
  );
  return { panes, focusedId, closed };
}

// The well-formed panes of a persisted list; a tab id met twice keeps its first pane.
function parsePaneList(list: Partial<Pane>[]): Pane[] {
  const seen = new Set<string>();
  const panes: Pane[] = [];
  for (const raw of list) {
    const tabs = normalizeTabs(raw?.tabs).filter((t) => !seen.has(t.id) && seen.add(t.id));
    if (tabs.length === 0 || typeof raw.id !== "string" || panes.some((p) => p.id === raw.id)) continue;
    const activeId = tabs.some((t) => t.id === raw.activeId) ? raw.activeId! : tabs[0].id;
    const size = Number(raw.size) > 0 ? Number(raw.size) : 1;
    panes.push({ id: raw.id, tabs, activeId, closed: [], size });
  }
  return panes;
}

/**
 * The panes a window starts with (lib/tabs.ts `initialState`, per pane). A
 * reload lands on the focused pane's tab showing the incoming URL, or opens it
 * there. A new window on `/` restores the last closed window's `snapshot`; a
 * new window on a deep link starts with that tab only.
 */
export function initialPanes(
  session: PanesState | null,
  snapshot: PanesState | null,
  url: string,
  ids: { tab: string; pane: string },
  now: number,
): PanesState {
  if (session) {
    const focused = focusedPane(session);
    if (tabUrl(focused.tabs.find((t) => t.id === focused.activeId)!) === url) return focusPane(session, focused.id, now);
    return openIn(session, focused.id, url, ids.tab, now).state;
  }
  if (snapshot && targetKey(url) === "home") {
    const base = { ...snapshot, closed: [] };
    const focused = focusedPane(base);
    const home = findInPane(focused, url);
    return home ? activateTab(base, home.id, now) : openIn(base, focused.id, url, ids.tab, now).state;
  }
  return { panes: [newPane(ids.pane, newTab(ids.tab, url, now))], focusedId: ids.pane, closed: [] };
}
