import { describe, expect, it } from "vitest";
import { addRoot, limitProblem, removeRoot, removesEverything, samePolicy, toPolicy, updateRoot } from "./satellitePolicy";

describe("toPolicy", () => {
  it("keeps what is valid and defaults the rest, whatever the file held", () => {
    const p = toPolicy({ roots: [{ path: "/a", write: true }, "junk", { path: "/b", commands: "yes" }], max_read_bytes: 2000 });
    expect(p.roots).toEqual([
      { path: "/a", write: true, commands: false, agents: false },
      { path: "/b", write: false, commands: false, agents: false },
    ]);
    expect(p.max_read_bytes).toBe(2000);
    expect(p.command_timeout_seconds).toBe(120);
    expect(toPolicy(null).roots).toEqual([]);
  });
});

describe("roots", () => {
  it("adds once, read only, and edits or removes by index", () => {
    let p = toPolicy({ roots: [] });
    p = addRoot(p, " /Users/me/projects ");
    p = addRoot(p, "/Users/me/projects");
    expect(p.roots).toEqual([{ path: "/Users/me/projects", write: false, commands: false, agents: false }]);
    p = updateRoot(p, 0, { commands: true });
    expect(p.roots[0].commands).toBe(true);
    expect(removeRoot(p, 0).roots).toEqual([]);
  });

  it("knows when a save would stop sharing everything", () => {
    const saved = toPolicy({ roots: [{ path: "/a" }] });
    expect(removesEverything(saved, removeRoot(saved, 0))).toBe(true);
    expect(removesEverything(toPolicy({ roots: [] }), toPolicy({ roots: [] }))).toBe(false);
    expect(samePolicy(saved, toPolicy({ roots: [{ path: "/a" }] }))).toBe(true);
  });
});

describe("limitProblem", () => {
  it("checks the ranges the satellite checks", () => {
    expect(limitProblem("command_timeout_seconds", 30)).toBeNull();
    expect(limitProblem("command_timeout_seconds", 0)).toMatch(/From 1/);
    expect(limitProblem("max_write_bytes", 999)).toMatch(/From 1000/);
  });
});
