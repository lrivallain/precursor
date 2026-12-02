import { describe, expect, it } from "vitest";
import { followedUrl, movedNotice } from "./workspaceRedirects";

describe("followedUrl", () => {
  it("opens a moved file at its new place, keeping the discussion", () => {
    const moved = { status: "moved", slug: "notes", path: "kept/a b.md", workspace_id: 2 } as const;
    expect(followedUrl(moved, "?chat=x")).toBe("/ws/notes/kept/a%20b.md?chat=x");
    expect(followedUrl({ ...moved, status: "missing" }, "")).toBeNull();
  });
});

describe("movedNotice", () => {
  it("names the last known place", () => {
    const missing = { status: "missing", slug: "notes", path: "r.md", workspace_id: 2 } as const;
    expect(movedNotice(missing)).toContain("moved or deleted (last known place: notes/r.md)");
  });
});
