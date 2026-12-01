import { describe, expect, it } from "vitest";
import {
  closeTabIn,
  dragSizes,
  focusNeighbour,
  initialPanes,
  canSplitPane,
  moveToPane,
  MIN_PANE_PX,
  mountedPaneIds,
  openIn,
  openToSide,
  parsePanes,
  reopenClosedIn,
  type PanesState,
} from "./panes";
import { panes } from "./panesFixture";
import { newTab, tabUrl } from "./tabs";

const urlsOf = (st: PanesState) => st.panes.map((p) => p.tabs.map(tabUrl));
const ids = (n: number) => ({ tab: `new${n}`, pane: `pane${n}` });

describe("openToSide", () => {
  it("creates a pane right of the focused one, halving its width, and focuses it", () => {
    const { state, id } = openToSide(panes(["/chats/a"]), "/topics/x", ids(1), 10);
    expect(urlsOf(state)).toEqual([["/chats/a"], ["/topics/x"]]);
    expect(state.focusedId).toBe("pane1");
    expect(state.panes.map((p) => p.size)).toEqual([0.5, 0.5]);
    expect(id).toBe("new1");
  });

  it("opens in the existing right pane, which dedupes on its own tabs only", () => {
    const st = panes(["/chats/a"], ["/chats/b"]);
    const { state, id } = openToSide(st, "/chats/b", ids(1), 10);
    expect(id).toBe("p1t0");
    expect(urlsOf(state)).toEqual([["/chats/a"], ["/chats/b"]]);
    // The same target may sit in two panes.
    const same = openToSide(st, "/chats/a", ids(2), 10).state;
    expect(urlsOf(same)).toEqual([["/chats/a"], ["/chats/b", "/chats/a"]]);
  });

  it("does nothing without a pane on the right when the focused one can't be split", () => {
    const st = { ...panes(["/a"], ["/b"]), focusedId: "p1" };
    const { state, id } = openToSide(st, "/c", ids(1), 10, false);
    expect(state).toBe(st);
    expect(id).toBeNull();
  });
});

describe("closeTabIn", () => {
  it("closes a pane with its last tab, gives its width to its neighbour and remembers the pane", () => {
    const st = { ...panes(["/a"], ["/b"]), focusedId: "p1" };
    const next = closeTabIn(st, "p1t0", 10);
    expect(urlsOf(next)).toEqual([["/a"]]);
    expect(next.panes[0].size).toBe(2);
    expect(next.focusedId).toBe("p0");
    expect(next.closed.map((t) => t.paneId)).toEqual(["p1"]);
  });

  it("keeps the last pane, its last tab going back home", () => {
    const next = closeTabIn(panes(["/a"]), "p0t0", 10);
    expect(urlsOf(next)).toEqual([["/"]]);
    expect(next.closed.map((t) => [t.id, t.paneId])).toEqual([["p0t0", "p0"]]);
  });
});

describe("reopenClosedIn", () => {
  it("puts a tab back in its pane, or in the focused one when its pane is gone", () => {
    const st = closeTabIn(panes(["/a", "/b"], ["/c", "/d"]), "p1t1", 10);
    const back = reopenClosedIn(st, 11);
    expect(urlsOf(back)).toEqual([["/a", "/b"], ["/c", "/d"]]);
    expect(back.focusedId).toBe("p1");
    const gone = closeTabIn({ ...panes(["/a"], ["/c"]), focusedId: "p1" }, "p1t0", 10);
    expect(urlsOf(reopenClosedIn(gone, 11))).toEqual([["/a", "/c"]]);
  });
});

describe("focusNeighbour", () => {
  it("moves the focus left and right without wrapping", () => {
    const st = panes(["/a"], ["/b"]);
    expect(focusNeighbour(st, 1, 1).focusedId).toBe("p1");
    expect(focusNeighbour(st, -1, 1)).toBe(st);
  });
});

describe("openIn", () => {
  it("opens in a background pane without focusing it", () => {
    const { state } = openIn(panes(["/a"], ["/b"]), "p1", "/c", "x", 5, { background: true });
    expect(state.focusedId).toBe("p0");
    expect(urlsOf(state)[1]).toEqual(["/b", "/c"]);
  });
});

describe("mountedPaneIds", () => {
  it("never drops a visible tab, whatever the cap", () => {
    const st = panes(["/a", "/b", "/c"], ["/d"]);
    const mounted = new Set(["p0t0", "p0t1", "p0t2", "p1t0"]);
    expect([...mountedPaneIds(st, mounted, 1)].sort()).toEqual(["p0t0", "p1t0"]);
    expect([...mountedPaneIds(st, mounted, 3)].sort()).toEqual(["p0t0", "p0t2", "p1t0"]);
  });
});

describe("dragSizes", () => {
  it("trades width between the two panes around the handle, down to the minimum", () => {
    const width = 1000;
    expect(dragSizes([1, 1], 0, 100, width)).toEqual([1.2, 0.8]);
    const far = dragSizes([1, 1], 0, -400, width);
    expect((far[0] / 2) * width).toBeCloseTo(MIN_PANE_PX);
    expect(dragSizes([1, 1], 1, 50, width)).toEqual([1, 1]);
  });

  it("splits a pane only into two of the minimum width", () => {
    // An 1100 px row: one pane splits, its 550 px halves don't (275 px each).
    expect(canSplitPane(panes(["/a"]), "p0", 1100)).toBe(true);
    const halves = openToSide(panes(["/a"]), "/b", ids(1), 10).state;
    expect(canSplitPane(halves, "pane1", 1100)).toBe(false);
    expect(canSplitPane(halves, "pane1", MIN_PANE_PX * 4)).toBe(true);
  });
});

describe("parsePanes", () => {
  it("reads a single tab list saved before panes as one pane", () => {
    const legacy = JSON.stringify({ tabs: [newTab("a", "/chats", 1)], activeId: "a", closed: [newTab("z", "/iq", 0)] });
    const st = parsePanes(legacy, "p")!;
    expect(urlsOf(st)).toEqual([["/chats"]]);
    expect(st.focusedId).toBe("p");
    expect(st.closed.map((t) => [t.id, t.paneId])).toEqual([["z", "p"]]);
  });

  it("keeps each closed tab's own pane hint when a malformed entry is dropped", () => {
    const raw = JSON.parse(JSON.stringify(panes(["/a"], ["/b"])));
    raw.version = 2;
    raw.closed = [{ bad: true, paneId: "p0" }, { ...newTab("z", "/iq", 0), paneId: "p1" }];
    expect(parsePanes(JSON.stringify(raw), "x")!.closed.map((t) => [t.id, t.paneId])).toEqual([["z", "p1"]]);
  });

  it("round-trips panes, dropping duplicate tab ids and empty panes", () => {
    const st = panes(["/a"], ["/b"]);
    const raw = JSON.parse(JSON.stringify(st));
    raw.panes.push({ id: "dup", tabs: [raw.panes[0].tabs[0]], activeId: "p0t0", size: 1 }, { id: "empty", tabs: [] });
    raw.focusedId = "p1";
    const back = parsePanes(JSON.stringify(raw), "x")!;
    expect(urlsOf(back)).toEqual([["/a"], ["/b"]]);
    expect(back.focusedId).toBe("p1");
    expect(parsePanes("{bad", "x")).toBeNull();
  });
});

describe("initialPanes", () => {
  it("opens a deep link in the focused pane of a reloaded window", () => {
    const session = { ...panes(["/a"], ["/b"]), focusedId: "p1" };
    const st = initialPanes(session, null, "/c", ids(1), 5);
    expect(urlsOf(st)).toEqual([["/a"], ["/b", "/c"]]);
    expect(initialPanes(session, null, "/b", ids(1), 5).focusedId).toBe("p1");
  });

  it("starts a new window on a deep link with that tab alone", () => {
    expect(urlsOf(initialPanes(null, panes(["/a"], ["/b"]), "/c", ids(1), 5))).toEqual([["/c"]]);
  });
});

describe("moveToPane", () => {
  it("moves a tab as it is to another pane, after its tab on screen, and focuses it there", () => {
    const st = panes(["/a", "/b"], ["/c", "/d"]);
    const tab = st.panes[0].tabs[1];
    const next = moveToPane(st, tab.id, "p1", "x", 10);
    expect(urlsOf(next)).toEqual([["/a"], ["/c", "/b", "/d"]]);
    expect(next.panes[1].tabs[1]).toMatchObject({ id: tab.id, history: tab.history, pinned: false });
    expect(next.panes[1].activeId).toBe(tab.id);
    expect(next.focusedId).toBe("p1");
    expect(urlsOf(moveToPane(st, tab.id, "p1", "x", 10, 0))[1]).toEqual(["/b", "/c", "/d"]);
  });

  it("shows the tab beside one moved away, and closes a pane left empty", () => {
    const st = panes(["/a", "/b"], ["/c"]);
    expect(moveToPane(st, "p0t0", "p1", "x", 10).panes[0].activeId).toBe("p0t1");
    const emptied = moveToPane(st, "p1t0", "p0", "x", 10);
    expect(urlsOf(emptied)).toEqual([["/a", "/c", "/b"]]);
    expect(emptied.panes[0].size).toBe(2);
  });

  it("moves to a new pane on either side, halving its pane, but not a pane's only tab", () => {
    const st = panes(["/a", "/b"]);
    const right = moveToPane(st, "p0t1", "new-right", "n", 10);
    expect(urlsOf(right)).toEqual([["/a"], ["/b"]]);
    expect(right.focusedId).toBe("n");
    expect(right.panes.map((p) => p.size)).toEqual([0.5, 0.5]);
    expect(urlsOf(moveToPane(st, "p0t1", "new-left", "n", 10))).toEqual([["/b"], ["/a"]]);
    expect(moveToPane(panes(["/a"]), "p0t0", "new-right", "n", 10)).toEqual(panes(["/a"]));
  });

  it("moves to a new pane at an edge of the row, halving the edge pane", () => {
    const st = panes(["/a"], ["/b", "/c"], ["/d"]);
    const left = moveToPane(st, "p1t1", "edge-left", "n", 10);
    expect(urlsOf(left)).toEqual([["/c"], ["/a"], ["/b"], ["/d"]]);
    expect(left.panes.map((p) => p.size)).toEqual([0.5, 0.5, 1, 1]);
    expect(left.focusedId).toBe("n");
    expect(urlsOf(moveToPane(st, "p1t1", "edge-right", "n", 10))).toEqual([["/a"], ["/b"], ["/d"], ["/c"]]);
  });

  it("closes the pane a tab dragged to an edge leaves empty, but keeps a lone tab on its own edge", () => {
    const st = panes(["/a"], ["/b"]);
    const swapped = moveToPane(st, "p0t0", "edge-right", "n", 10);
    expect(urlsOf(swapped)).toEqual([["/b"], ["/a"]]);
    expect(swapped.panes.map((p) => p.size)).toEqual([1, 1]);
    expect(moveToPane(st, "p0t0", "edge-left", "n", 10)).toBe(st);
  });

  it("allows a copy of the same target in the destination", () => {
    const next = moveToPane(panes(["/a", "/b"], ["/a"]), "p0t0", "p1", "x", 10);
    expect(urlsOf(next)).toEqual([["/b"], ["/a", "/a"]]);
  });
});

