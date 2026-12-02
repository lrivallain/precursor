// The Files tree's row menu (#559): which actions a file or folder offers, and
// where the menu opens. Pure helpers, no React; the labels and handlers live in
// components/FileTreeMenu.tsx.
import { isCanvasFolder } from "./canvasFolders";
import type { WorkspaceFileNode } from "./types";

export type FileTreeAction =
  | "open"
  | "open-tab"
  | "new-file"
  | "new-folder"
  | "open-conversation"
  | "rename"
  | "reset-name"
  | "move"
  | "download"
  | "copy-path"
  | "delete";

export interface FileTreeMenuContext {
  /** The workspace holds the conversations' canvases (#556). */
  canvas: boolean;
  /** The workspace holds the agent and workflow definitions: nothing moves out of it. */
  definitions: boolean;
  /** "Move to workspace…" is wired (the tree knows its workspace). */
  canMove: boolean;
}

/** The actions of a row's menu, in the order the menu lists them. */
export function fileTreeActions(node: WorkspaceFileNode, ctx: FileTreeMenuContext): FileTreeAction[] {
  const move: FileTreeAction[] = ctx.canMove && !ctx.definitions ? ["move"] : [];
  if (node.type === "file") {
    return ["open", "open-tab", "rename", ...move, "download", "copy-path", "delete"];
  }
  const named = ctx.canvas && isCanvasFolder(node);
  return [
    "new-file",
    "new-folder",
    ...(named && node.conversation ? (["open-conversation"] as const) : []),
    "rename",
    ...(named && node.custom_name ? (["reset-name"] as const) : []),
    ...move,
    "delete",
  ];
}

/** "Rename", or "Rename display name" on a canvas folder (its folder on disk keeps its id). */
export function renameLabel(node: WorkspaceFileNode, canvas: boolean): string {
  return canvas && isCanvasFolder(node) ? "Rename display name" : "Rename";
}

/** Shift+F10 or the ContextMenu key: open a focused row's menu from the keyboard. */
export function isMenuKey(e: { key: string; shiftKey: boolean }): boolean {
  return e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey);
}

/**
 * Where the menu opens: at the pointer, or below the row's start when the
 * keyboard opened it (a keyboard `contextmenu` event has no pointer position).
 */
export function menuAnchor(
  e: { clientX: number; clientY: number } | null,
  rect: { left: number; bottom: number },
): { x: number; y: number } {
  if (e && (e.clientX !== 0 || e.clientY !== 0)) return { x: e.clientX, y: e.clientY };
  return { x: rect.left + 16, y: rect.bottom };
}

/**
 * A "Rename" asked from the menu: the row whose title turns into its field.
 * `n` grows with each request so `InlineTitle` sees a new one; the request is
 * acknowledged once the field opened, so a later change of the title (a canvas
 * folder's new display name) or a remount of the row doesn't open it again.
 */
export interface EditRequest {
  path: string;
  n: number;
}

export const NO_EDIT: EditRequest = { path: "", n: 0 };

export function requestEdit(r: EditRequest, path: string): EditRequest {
  return { path, n: r.n + 1 };
}

/** What a row passes to `InlineTitle`'s `editRequest` (0: nothing pending). */
export function editRequestFor(r: EditRequest, path: string): number {
  return r.path !== "" && r.path === path ? r.n : 0;
}

/** Done with the pending request: every row reads 0 until the next one. */
export function acknowledgeEdit(r: EditRequest): EditRequest {
  return r.path === "" ? r : { path: "", n: r.n };
}
