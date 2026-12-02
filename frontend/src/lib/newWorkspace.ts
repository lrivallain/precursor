/** What the "New workspace" dialog makes: a clone, an empty folder, or an existing folder. */
export type NewWorkspaceKind = "git" | "local" | "folder";

/** The last segment of a folder path, which names an attached folder by default. */
export function folderName(path: string): string {
  const parts = path.trim().split(/[\\/]+/).filter(Boolean);
  const last = parts[parts.length - 1] ?? "";
  return last === "~" ? "" : last;
}

/** How removing a workspace is described: an attached folder stays on disk. */
export function removeWorkspaceMessage(ws: { name: string; kind: string; path?: string | null }): string {
  if (ws.path) {
    return `Remove "${ws.name}" from Precursor? The folder ${ws.path} and its files stay on disk.`;
  }
  return ws.kind === "local"
    ? `Remove "${ws.name}"? This deletes the local folder and its files.`
    : `Remove "${ws.name}"? This deletes the local working copy (the remote repo is untouched).`;
}
