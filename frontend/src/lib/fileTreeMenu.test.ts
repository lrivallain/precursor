import { describe, expect, it } from "vitest";
import { fileTreeActions, isMenuKey, menuAnchor, renameLabel } from "./fileTreeMenu";
import type { WorkspaceFileNode } from "./types";

const ID = "11111111-1111-4111-8111-111111111111";
const blank = { label: null, display_name: null, custom_name: false, conversation: null };

function node(path: string, type: "file" | "dir", extra: Partial<WorkspaceFileNode> = {}): WorkspaceFileNode {
  return { ...blank, path, name: path.split("/").pop()!, type, ...extra };
}

const plain = { canvas: false, definitions: false, canMove: true };

describe("fileTreeActions", () => {
  it("lists every action of a file", () => {
    expect(fileTreeActions(node("docs/a.md", "file"), plain)).toEqual([
      "open",
      "open-tab",
      "rename",
      "move",
      "download",
      "copy-path",
      "delete",
    ]);
  });

  it("lists every action of a plain folder", () => {
    expect(fileTreeActions(node("docs", "dir"), plain)).toEqual([
      "new-file",
      "new-folder",
      "rename",
      "move",
      "delete",
    ]);
  });

  it("offers no move out of the definitions home, nor without a workspace", () => {
    expect(fileTreeActions(node("a.md", "file"), { ...plain, definitions: true })).not.toContain("move");
    expect(fileTreeActions(node("docs", "dir"), { ...plain, canMove: false })).not.toContain("move");
  });

  it("adds the conversation and name reset on a canvas folder", () => {
    const folder = node(ID, "dir", {
      display_name: "Diagrams",
      custom_name: true,
      conversation: { kind: "topic", id: 3, title: "TCP" },
    });
    const canvas = { ...plain, canvas: true };
    expect(fileTreeActions(folder, canvas)).toEqual([
      "new-file",
      "new-folder",
      "open-conversation",
      "rename",
      "reset-name",
      "move",
      "delete",
    ]);
    // The same folder name outside the canvas workspace is a plain folder.
    expect(fileTreeActions(folder, plain)).not.toContain("reset-name");
    // A folder without a conversation or a custom name has neither entry.
    expect(fileTreeActions(node(ID, "dir"), canvas)).toEqual(fileTreeActions(node("x", "dir"), plain));
  });
});

describe("renameLabel", () => {
  it("renames a canvas folder's display name only", () => {
    expect(renameLabel(node(ID, "dir"), true)).toBe("Rename display name");
    expect(renameLabel(node(`${ID}/a.mmd`, "file"), true)).toBe("Rename");
    expect(renameLabel(node(ID, "dir"), false)).toBe("Rename");
  });
});

describe("isMenuKey", () => {
  it("matches Shift+F10 and the ContextMenu key", () => {
    expect(isMenuKey({ key: "ContextMenu", shiftKey: false })).toBe(true);
    expect(isMenuKey({ key: "F10", shiftKey: true })).toBe(true);
    expect(isMenuKey({ key: "F10", shiftKey: false })).toBe(false);
    expect(isMenuKey({ key: "Enter", shiftKey: true })).toBe(false);
  });
});

describe("menuAnchor", () => {
  const rect = { left: 40, bottom: 100 };
  it("opens at the pointer", () => {
    expect(menuAnchor({ clientX: 12, clientY: 34 }, rect)).toEqual({ x: 12, y: 34 });
  });
  it("opens under the row from the keyboard", () => {
    expect(menuAnchor({ clientX: 0, clientY: 0 }, rect)).toEqual({ x: 56, y: 100 });
    expect(menuAnchor(null, rect)).toEqual({ x: 56, y: 100 });
  });
});
