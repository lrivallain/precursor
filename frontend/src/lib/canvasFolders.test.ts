import { describe, expect, it } from "vitest";
import { filterByQuery, folderHint, isCanvasFolder, nodeTitle, sortByTitle } from "./canvasFolders";
import type { WorkspaceFileNode } from "./types";

const A = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";

const blank = { label: null, display_name: null, custom_name: false, conversation: null };

function dir(path: string, extra: Partial<WorkspaceFileNode> = {}): WorkspaceFileNode {
  return { ...blank, path, name: path.split("/").pop()!, type: "dir", ...extra };
}
function file(path: string): WorkspaceFileNode {
  return { ...blank, path, name: path.split("/").pop()!, type: "file" };
}

const files: WorkspaceFileNode[] = [
  dir(A, {
    display_name: "Network diagrams",
    custom_name: true,
    label: "Topic: TCP talk",
    conversation: { kind: "topic", id: 3, title: "TCP talk" },
  }),
  dir(B, { display_name: "Budget", label: "Chat: Budget", conversation: { kind: "chat", id: 7, title: "Budget" } }),
  file(`${A}/handshake.canvas.html`),
  file(`${A}/flow.mmd`),
  dir(`${A}/.state`),
  file(`${B}/costs.svg`),
];

describe("canvas folders", () => {
  it("shows the display name and keeps the id as a hint", () => {
    expect(nodeTitle(files[0])).toBe("Network diagrams");
    expect(nodeTitle(files[2])).toBe("handshake.canvas.html");
    expect(folderHint(files[0])).toBe(`Topic: TCP talk\nFolder: ${A}`);
    expect(folderHint(dir("plain"))).toBeUndefined();
  });

  it("tells canvas folders from the rest", () => {
    expect(isCanvasFolder(files[0])).toBe(true);
    expect(isCanvasFolder(files[2])).toBe(false);
    expect(isCanvasFolder(dir(`${A}/sub`))).toBe(false);
    expect(isCanvasFolder(dir("notes"))).toBe(false);
  });

  it("sorts folders first, by title", () => {
    const sorted = sortByTitle(files.slice(0, 3).map((node) => ({ node })));
    expect(sorted.map((s) => nodeTitle(s.node))).toEqual([
      "Budget",
      "Network diagrams",
      "handshake.canvas.html",
    ]);
  });

  it("searches file names, display names and conversation titles", () => {
    const paths = (q: string) => filterByQuery(files, q).map((f) => f.path);
    expect(paths("")).toHaveLength(files.length);
    expect(paths("flow")).toEqual([A, `${A}/flow.mmd`]);
    expect(paths("network")).toEqual([A, `${A}/handshake.canvas.html`, `${A}/flow.mmd`]);
    expect(paths("tcp")).toEqual([A, `${A}/handshake.canvas.html`, `${A}/flow.mmd`]);
    expect(paths("BUDGET")).toEqual([B, `${B}/costs.svg`]);
    expect(paths("nothing")).toEqual([]);
  });
});
