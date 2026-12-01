import { describe, expect, it } from "vitest";
import {
  closeOthers,
  closeTab,
  cycleId,
  initialState,
  mountedIds,
  moveCursor,
  moveTab,
  navigate,
  newTab,
  openTab,
  parseState,
  reopenClosed,
  setPinned,
  tabUrl,
  targetKey,
  type TabsState,
} from "./tabs";

function state(...urls: string[]): TabsState {
  const tabs = urls.map((url, i) => newTab(`t${i}`, url, i));
  return { tabs, activeId: "t0", closed: [] };
}

describe("targetKey", () => {
  it("matches the permalink forms of one topic", () => {
    expect(targetKey("/t/abc")).toBe(targetKey("/topics/id/abc"));
  });

  it("matches a topic's readable paths on its slug, whatever the collection and ancestors", () => {
    expect(targetKey("/topics/work/parent/child")).toBe(targetKey("/topics/home/child#message=1"));
  });

  it("treats a workflow run as its workflow and ignores the query and hash", () => {
    expect(targetKey("/workflows/4/run/latest")).toBe("workflows/4");
    expect(targetKey("/chats/plan?q=x")).toBe("chats/plan");
    expect(targetKey("/")).toBe("home");
  });
});

describe("openTab", () => {
  it("opens after the active tab and activates it", () => {
    const { state: next, id } = openTab(state("/", "/chats/a"), "/iq", "n", 10);
    expect(next.tabs.map((t) => t.id)).toEqual(["t0", "n", "t1"]);
    expect(next.activeId).toBe(id);
  });

  it("activates the tab already showing the target instead of duplicating it", () => {
    const { state: next, id } = openTab(state("/", "/topics/c/x"), "/topics/d/x", "n", 10);
    expect(id).toBe("t1");
    expect(next.tabs).toHaveLength(2);
    expect(next.activeId).toBe("t1");
  });

  it("moves the tab already showing the target to the URL asked for", () => {
    const { state: next, id } = openTab(state("/", "/workflows/4/run/1"), "/workflows/4/run/2", "n", 10);
    expect(id).toBe("t1");
    expect(tabUrl(next.tabs[1])).toBe("/workflows/4/run/2");
    expect(next.tabs[1].history).toEqual(["/workflows/4/run/1", "/workflows/4/run/2"]);
  });

  it("leaves the active tab alone in the background", () => {
    const { state: next } = openTab(state("/"), "/iq", "n", 10, { background: true });
    expect(next.activeId).toBe("t0");
    expect(next.tabs).toHaveLength(2);
  });

  it("allows a second home tab when asked", () => {
    const { state: next } = openTab(state("/"), "/", "n", 10, { allowDuplicate: true });
    expect(next.tabs).toHaveLength(2);
  });
});

describe("close and reopen", () => {
  it("activates the right neighbour, then the left one at the end", () => {
    const s = { ...state("/a", "/b", "/c"), activeId: "t1" };
    expect(closeTab(s, "t1", 5).activeId).toBe("t2");
    expect(closeTab({ ...s, activeId: "t2" }, "t2", 5).activeId).toBe("t1");
  });

  it("replaces the last tab with a new home tab, which Reopen undoes", () => {
    const next = closeTab(state("/iq"), "t0", 5);
    expect(next.tabs).toHaveLength(1);
    expect(next.tabs[0].history).toEqual(["/"]);
    expect(next.tabs[0].id).not.toBe("t0");
    const back = reopenClosed(next, 6);
    expect(back.activeId).toBe("t0");
    expect(tabUrl(back.tabs.find((t) => t.id === "t0")!)).toBe("/iq");
  });

  it("reopens the last closed tab where it was", () => {
    const closed = closeTab({ ...state("/a", "/b"), activeId: "t1" }, "t1", 5);
    const back = reopenClosed(closed, 6);
    expect(back.tabs.map((t) => t.id)).toEqual(["t0", "t1"]);
    expect(back.activeId).toBe("t1");
    expect(back.closed).toHaveLength(0);
  });

  it("closes the others but keeps pinned tabs", () => {
    const s = setPinned(state("/a", "/b", "/c"), "t2", true);
    const next = closeOthers(s, "t1", 5);
    expect(next.tabs.map((t) => t.id)).toEqual(["t2", "t1"]);
    expect(next.closed.map((t) => t.id)).toEqual(["t0"]);
  });
});

describe("order", () => {
  it("pins to the front and keeps a moved tab within its group", () => {
    const s = setPinned(state("/a", "/b", "/c"), "t2", true);
    expect(s.tabs.map((t) => t.id)).toEqual(["t2", "t0", "t1"]);
    expect(moveTab(s, "t1", 0).tabs.map((t) => t.id)).toEqual(["t2", "t1", "t0"]);
  });

  it("cycles with wrap-around", () => {
    const s = state("/a", "/b", "/c");
    expect(cycleId(s, 1)).toBe("t1");
    expect(cycleId(s, -1)).toBe("t2");
  });
});

describe("history", () => {
  it("pushes, drops Forward entries and moves its cursor within bounds", () => {
    let tab = newTab("t", "/a", 0);
    tab = navigate(navigate(tab, "/b", false), "/c", false);
    tab = moveCursor(moveCursor(tab, -1), -5);
    expect(tabUrl(tab)).toBe("/a");
    tab = navigate(tab, "/d", false);
    expect(tab.history).toEqual(["/a", "/d"]);
    expect(navigate(tab, "/e", true).history).toEqual(["/a", "/e"]);
  });
});

describe("mountedIds", () => {
  it("discards the least recently active, never the active or a pinned tab", () => {
    let s = state("/a", "/b", "/c", "/d");
    s = setPinned(s, "t0", true);
    s = { ...s, activeId: "t3" };
    const mounted = mountedIds(s, new Set(["t0", "t1", "t2"]), 2);
    expect([...mounted].sort()).toEqual(["t0", "t3"]);
  });

  it("does not mount a tab that was never shown", () => {
    expect([...mountedIds(state("/a", "/b"), new Set(), 6)]).toEqual(["t0"]);
  });
});

describe("initialState", () => {
  const saved = { ...state("/", "/chats/a"), activeId: "t1" };

  it("lands a reload on its own tab", () => {
    const s = initialState(saved, null, "/chats/a", "n", 9);
    expect(s.tabs).toHaveLength(2);
    expect(s.activeId).toBe("t1");
  });

  it("opens a deep link in the window's tabs, or activates the tab showing it", () => {
    expect(initialState(saved, null, "/iq", "n", 9).activeId).toBe("n");
    expect(initialState(saved, null, "/", "n", 9).activeId).toBe("t0");
  });

  it("restores the last closed window on / and starts a deep link alone", () => {
    expect(initialState(null, saved, "/", "n", 9).tabs).toHaveLength(2);
    const alone = initialState(null, saved, "/iq", "n", 9);
    expect(alone.tabs.map((t) => tabUrl(t))).toEqual(["/iq"]);
  });

  it("reads back a persisted state and rejects junk", () => {
    expect(parseState(JSON.stringify(saved))?.activeId).toBe("t1");
    expect(parseState("{nope")).toBeNull();
    expect(parseState(JSON.stringify({ tabs: [{ id: 1 }] }))).toBeNull();
  });
});
