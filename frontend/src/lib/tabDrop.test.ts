import { describe, expect, it } from "vitest";
import { panes } from "./panesFixture";
import { barDropIndex, edgeShare, edgeZones } from "./tabDrop";

describe("barDropIndex", () => {
  const tabs = panes(["/a", "/b", "/c"]).panes[0].tabs;

  it("counts without the dragged tab when it comes from the same bar", () => {
    expect(barDropIndex(tabs, "p0t0", "p0t2", "before")).toBe(1);
    expect(barDropIndex(tabs, "p0t0", "p0t2", "after")).toBe(2);
    expect(barDropIndex(tabs, "p0t2", "p0t0", "before")).toBe(0);
  });

  it("counts every tab when it comes from another bar", () => {
    expect(barDropIndex(tabs, "other", "p0t1", "before")).toBe(1);
    expect(barDropIndex(tabs, "other", "p0t2", "after")).toBe(3);
  });
});

describe("edgeZones", () => {
  const yes = () => true;

  it("offers no edge when nothing is dragged", () => {
    expect(edgeZones(panes(["/a", "/b"]), null, yes)).toEqual({ left: false, right: false });
  });

  it("offers both edges for a tab whose pane keeps another", () => {
    expect(edgeZones(panes(["/a", "/b"]), "p0t1", yes)).toEqual({ left: true, right: true });
  });

  it("hides the edge a pane's only tab already sits on", () => {
    expect(edgeZones(panes(["/a"], ["/b"]), "p0t0", yes)).toEqual({ left: false, right: true });
    expect(edgeZones(panes(["/a"], ["/b"]), "p1t0", yes)).toEqual({ left: true, right: false });
  });

  it("asks whether the pane at that edge can halve", () => {
    const st = panes(["/a"], ["/b", "/c"]);
    expect(edgeZones(st, "p1t1", (id) => id === "p1")).toEqual({ left: false, right: true });
  });
});

describe("edgeShare", () => {
  it("is half the row when splitting a single pane", () => {
    expect(edgeShare(panes(["/a", "/b"]), "p0t1", "right")).toBe(0.5);
  });

  it("is half the edge pane's share when splitting one of several", () => {
    expect(edgeShare(panes(["/a", "/b"], ["/c"]), "p0t1", "right")).toBe(0.25);
    expect(edgeShare(panes(["/a"], ["/b"], ["/c", "/d"]), "p2t1", "left")).toBeCloseTo(1 / 6);
  });

  it("counts the width a closing source pane hands to the edge pane", () => {
    expect(edgeShare(panes(["/a"], ["/b"]), "p0t0", "right")).toBe(0.5);
  });

  it("is 0 when the drop can't move the tab", () => {
    expect(edgeShare(panes(["/a"], ["/b"]), "p0t0", "left")).toBe(0);
  });
});
