import { describe, expect, it } from "vitest";
import { ancestorDirs, droppedPath, followedPath, renamedPath, revealPath } from "./fileTreePaths";

describe("ancestorDirs", () => {
  it("lists the containing folders, outermost first", () => {
    expect(ancestorDirs("a/b/c.md")).toEqual(["a", "a/b"]);
  });

  it("is empty for a file at the root", () => {
    expect(ancestorDirs("c.md")).toEqual([]);
  });
});

describe("revealPath", () => {
  it("opens every collapsed ancestor and keeps other folders", () => {
    const collapsed = new Set(["a", "a/b", "x"]);
    expect([...revealPath(collapsed, "a/b/c.md")]).toEqual(["x"]);
  });

  it("returns the same set when the path is already visible", () => {
    const collapsed = new Set(["x"]);
    expect(revealPath(collapsed, "a/b/c.md")).toBe(collapsed);
  });
});

describe("renamedPath / droppedPath", () => {
  it("renames in place and drops into a folder", () => {
    expect(renamedPath("a/b.md", " c.md ")).toBe("a/c.md");
    expect(renamedPath("b.md", "/c.md/")).toBe("c.md");
    expect(renamedPath("a/b.md", "  ")).toBeNull();
    expect(droppedPath("a/b.md", "")).toBe("b.md");
    expect(droppedPath("b.md", "x/y")).toBe("x/y/b.md");
  });
});

describe("followedPath", () => {
  it("follows the file or a file inside the moved folder", () => {
    expect(followedPath("a/b.md", "a/b.md", "c.md")).toBe("c.md");
    expect(followedPath("a/b/c.md", "a/b", "x")).toBe("x/c.md");
    expect(followedPath("a/bc.md", "a/b", "x")).toBeNull();
    expect(followedPath(null, "a", "x")).toBeNull();
  });
});
