/** The folders that contain `path`, outermost first: "a/b/c.md" → ["a", "a/b"]. */
export function ancestorDirs(path: string): string[] {
  const parts = path.split("/").filter(Boolean);
  return parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join("/"));
}

/**
 * `collapsed` with every folder holding `path` opened, so the file shows in
 * the tree as if it had been browsed to. Returns the same set when nothing
 * changes, so a React state update is a no-op.
 */
export function revealPath(collapsed: Set<string>, path: string): Set<string> {
  const closed = ancestorDirs(path).filter((dir) => collapsed.has(dir));
  if (closed.length === 0) return collapsed;
  const next = new Set(collapsed);
  closed.forEach((dir) => next.delete(dir));
  return next;
}

/** `oldPath` renamed to `newName` in the same folder; null for a blank name. */
export function renamedPath(oldPath: string, newName: string): string | null {
  const cleaned = newName.trim().replace(/^\/+|\/+$/g, "").replace(/\/{2,}/g, "/");
  if (!cleaned) return null;
  const slash = oldPath.lastIndexOf("/");
  return slash === -1 ? cleaned : `${oldPath.slice(0, slash)}/${cleaned}`;
}

/** `src` dropped into `targetDir` ("" = the root). */
export function droppedPath(src: string, targetDir: string): string {
  const name = src.slice(src.lastIndexOf("/") + 1);
  return targetDir ? `${targetDir}/${name}` : name;
}

/** Where `active` is once `from` moved to `to`: null when the move didn't take it. */
export function followedPath(active: string | null, from: string, to: string): string | null {
  if (active === null) return null;
  if (active === from) return to;
  return active.startsWith(`${from}/`) ? to + active.slice(from.length) : null;
}
