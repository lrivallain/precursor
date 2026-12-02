// Canvas folders in the Files tree (#556): each is named after its
// conversation's id on disk, and shown under a display name instead (the name
// the user gave it, else the conversation's title). Pure helpers, no React.
import type { WorkspaceFileNode } from "./types";

/** What the tree shows for a node: its display name, else its file name. */
export function nodeTitle(node: WorkspaceFileNode): string {
  return node.display_name || node.name;
}

/** The hover hint of a canvas folder: what it belongs to, and its id on disk. */
export function folderHint(node: WorkspaceFileNode): string | undefined {
  if (!node.display_name) return node.label ?? undefined;
  return [node.label, `Folder: ${node.name}`].filter(Boolean).join("\n");
}

/** Sort siblings by what the tree shows: folders first, then by title. */
export function sortByTitle<T extends { node: WorkspaceFileNode }>(items: T[]): T[] {
  return [...items].sort((a, b) => {
    if (a.node.type !== b.node.type) return a.node.type === "dir" ? -1 : 1;
    return nodeTitle(a.node).localeCompare(nodeTitle(b.node), undefined, {
      sensitivity: "base",
      numeric: true,
    });
  });
}

function topFolder(path: string): string {
  const slash = path.indexOf("/");
  return slash === -1 ? path : path.slice(0, slash);
}

function parents(path: string): string[] {
  const parts = path.split("/");
  return parts.slice(1).map((_, i) => parts.slice(0, i + 1).join("/"));
}

/**
 * The nodes left when searching for `query`: files whose name matches, or
 * that sit in a top-level folder whose display name, conversation title or id
 * matches, plus the folders on the way to them. An empty query keeps them all.
 */
export function filterByQuery(files: WorkspaceFileNode[], query: string): WorkspaceFileNode[] {
  const q = query.trim().toLowerCase();
  if (!q) return files;
  const hit = (text: string | null | undefined) => !!text && text.toLowerCase().includes(q);
  const byPath = new Map(files.map((f) => [f.path, f]));
  const folderHit = (path: string): boolean => {
    const top = byPath.get(topFolder(path));
    if (!top || top.type !== "dir") return false;
    return hit(top.display_name) || hit(top.conversation?.title) || hit(top.name);
  };
  const keep = new Set<string>();
  for (const f of files) {
    if (f.type !== "file" || !(hit(f.name) || folderHit(f.path))) continue;
    keep.add(f.path);
    for (const p of parents(f.path)) keep.add(p);
  }
  // A matching folder with nothing in it yet still shows up.
  for (const f of files) {
    if (f.type === "dir" && !f.path.includes("/") && folderHit(f.path)) keep.add(f.path);
  }
  return files.filter((f) => keep.has(f.path));
}

const CONVERSATION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Whether a node is a conversation's top-level folder in the canvas workspace. */
export function isCanvasFolder(node: WorkspaceFileNode): boolean {
  return node.type === "dir" && CONVERSATION_ID.test(node.path);
}
