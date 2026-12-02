import { describe, expect, it } from "vitest";
import { defaultMoveName, folderOptions, joinTarget, moveTargets } from "./moveToWorkspace";
import type { Workspace, WorkspaceFileNode } from "./types";

const ws = (id: number, extra: Partial<Workspace> = {}) => ({ id, name: `W${id}`, ...extra }) as Workspace;

describe("moveTargets", () => {
  it("leaves out the source, the Canvas and the definitions workspaces", () => {
    const list = [ws(1), ws(2, { hosts_canvases: true }), ws(3, { hosts_definitions: true }), ws(4)];
    expect(moveTargets(list, 1).map((w) => w.id)).toEqual([4]);
  });
});

describe("folderOptions", () => {
  it("lists the root then each folder", () => {
    const files = [
      { path: "b", name: "b", type: "dir" },
      { path: "a.md", name: "a.md", type: "file" },
      { path: "a", name: "a", type: "dir" },
    ] as WorkspaceFileNode[];
    expect(folderOptions(files).map((o) => o.value)).toEqual(["", "a", "b"]);
  });
});

describe("defaultMoveName", () => {
  it("names a canvas folder after its display name", () => {
    expect(defaultMoveName({ name: "0f8f", display_name: "Net / diagrams" })).toBe("Net - diagrams");
    expect(defaultMoveName({ name: "a.md", display_name: null })).toBe("a.md");
    expect(defaultMoveName({ name: "x", display_name: "..." })).toBe("x");
  });
});

describe("joinTarget", () => {
  it("joins a folder and a name, refusing unusable names", () => {
    expect(joinTarget("", "a.md")).toBe("a.md");
    expect(joinTarget("/docs/", " a.md ")).toBe("docs/a.md");
    expect(joinTarget("docs", "")).toBeNull();
    expect(joinTarget("docs", "a/b")).toBeNull();
    expect(joinTarget("docs", "..")).toBeNull();
  });
});
