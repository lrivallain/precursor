// Where a workspace path is now (issue #557). A file moved to another
// workspace leaves its old place mentioned in messages, canvas fences and
// tool-call links; the backend answers where it went (`GET /api/workspaces/resolve`).

import { useEffect, useState, useSyncExternalStore } from "react";
import { call } from "./apiClient";
import { Emitter } from "./externalStore";
import type * as Api from "./generated/apiTypes";
import { useRouteSource } from "./useRoute";
import { parseWsRoute, type WsDiscussionRef } from "./routes";
import { followedPath } from "./fileTreePaths";
import type { WorkspaceFileNode } from "./types";
import { openWorkspaceFile, resolveLinkedFile, workspaceFileUrl } from "./workspaceLink";

export type ResolvedPath = Api.ResolvedPath;

const cache = new Map<string, Promise<ResolvedPath>>();
// Bumped when resolutions are forgotten, so mounted readers ask again.
const forgotten = new Emitter();

/** Resolve once per page and path; a failed lookup is asked again next time. */
export function resolveWorkspacePath(slug: string, path: string): Promise<ResolvedPath> {
  const key = `${slug}\n${path}`;
  let found = cache.get(key);
  if (!found) {
    found = call("GET /api/workspaces/resolve", { query: { slug, path } });
    cache.set(key, found);
    found.catch(() => cache.delete(key));
  }
  return found;
}

/** Forget what was resolved (after a move or rename made in this window). */
export function clearResolvedPaths(): void {
  cache.clear();
  forgotten.emit();
}

/** Forget one path, so its readers resolve it again (a canvas's Reload). */
export function forgetResolvedPath(slug: string, path: string): void {
  cache.delete(`${slug}\n${path}`);
  forgotten.emit();
}

/** What a moved or missing file says where its old place is shown. */
export function movedNotice(found: ResolvedPath): string {
  const where = found.slug ? `${found.slug}/${found.path}` : found.path;
  return found.status === "missing"
    ? `This file was moved or deleted (last known place: ${where}).`
    : `This file moved to ${where}.`;
}

/** Same query (the discussion beside the file), new place. */
export function followedUrl(found: ResolvedPath, search: string): string | null {
  if (found.status !== "moved" || !found.slug) return null;
  const url = workspaceFileUrl(found.slug, found.path);
  return url ? `${url}${search}` : null;
}

/**
 * A deep link to a file this tree doesn't have: follow it to where it moved,
 * or report it missing.
 */
export function useFollowMovedFile(
  slug: string,
  path: string | null | undefined,
  known: boolean,
  onMissing: (message: string) => void,
): void {
  const route = useRouteSource();
  useEffect(() => {
    if (!path || known) return;
    let live = true;
    void resolveWorkspacePath(slug, path)
      .then((found) => {
        if (!live || found.status === "here") return;
        // Through the open-file event: it switches the active workspace too.
        if (followedUrl(found, "") && found.slug) {
          const { discussion } = parseWsRoute(route.location());
          openWorkspaceFile(found.slug, found.path, discussion, true);
        } else onMissing(movedNotice(found));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, path, known]);
}

/**
 * Where a canvas or file reference resolves now; null while first asking. It
 * asks again when resolutions are forgotten, keeping the last answer meanwhile.
 */
export function useResolvedPath(slug: string, path: string): ResolvedPath | null {
  const [found, setFound] = useState<ResolvedPath | null>(null);
  const epoch = useSyncExternalStore(forgotten.subscribe, forgotten.getVersion);
  useEffect(() => setFound(null), [slug, path]);
  useEffect(() => {
    let live = true;
    // A failed lookup leaves the workspace unknown (`workspace_id: null`):
    // whoever writes resolves it again rather than guessing.
    resolveWorkspacePath(slug, path)
      .then((r) => live && setFound(r))
      .catch(() => live && setFound({ status: "here", slug, path, workspace_id: null }));
    return () => {
      live = false;
    };
  }, [slug, path, epoch]);
  return found;
}

// The Files view's side of "Move to workspace…": the open file, and the
// unsaved changes in its editor, must not be left pointing at the old place.
export interface MoveAwayHandlers {
  /** Whether `path` may move now; false (with the reason shown) holds it back. */
  beforeMoveAway: (path: string) => boolean;
  onMovedAway: (path: string, result: Api.FileMoveResult) => void;
}

/**
 * Moves away from a workspace view: a deep link to a file that left follows
 * it (or says it's missing), and the open file follows a move made here.
 */
export function useMoveAway({
  slug,
  linkedPath,
  files,
  activePath,
  dirty,
  discussion,
  refreshFiles,
  setError,
}: {
  slug: string;
  /** The file the URL names; `files` is null until the tree has loaded. */
  linkedPath: string | null;
  files: readonly WorkspaceFileNode[] | null;
  activePath: string | null;
  dirty: boolean;
  discussion: WsDiscussionRef | null;
  refreshFiles: () => Promise<unknown>;
  setError: (message: string | null) => void;
}): MoveAwayHandlers {
  // A loaded empty tree is an answer too (its last file moved away).
  const known = !linkedPath || files === null || resolveLinkedFile([...files], linkedPath) !== null;
  useFollowMovedFile(slug, linkedPath, known, (message) => setError(message));
  return {
    beforeMoveAway: (path) => {
      if (!dirty || followedPath(activePath, path, path) === null) return true;
      setError(`Save or discard your changes to ${activePath} before moving it.`);
      return false;
    },
    onMovedAway: (path, result) => {
      const moved = followedPath(activePath, path, result.node.path);
      // The open file went: open it where it is now (its workspace's view).
      if (moved !== null) openWorkspaceFile(result.slug, moved, discussion, true);
      else void refreshFiles();
    },
  };
}
