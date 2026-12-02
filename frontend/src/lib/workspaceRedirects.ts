// Where a workspace path is now (issue #557). A file moved to another
// workspace leaves its old place mentioned in messages, canvas fences and
// tool-call links; the backend answers where it went (`GET /api/workspaces/resolve`).

import { useEffect, useState } from "react";
import { call } from "./apiClient";
import type * as Api from "./generated/apiTypes";
import { useRouteSource } from "./useRoute";
import { parseWsRoute } from "./routes";
import { openWorkspaceFile, workspaceFileUrl } from "./workspaceLink";

export type ResolvedPath = Api.ResolvedPath;

const cache = new Map<string, Promise<ResolvedPath>>();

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

/** Forget what was resolved (after a move made in this window). */
export function clearResolvedPaths(): void {
  cache.clear();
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

/** Where a canvas or file reference resolves now; null while asking. */
export function useResolvedPath(slug: string, path: string): ResolvedPath | null {
  const [found, setFound] = useState<ResolvedPath | null>(null);
  useEffect(() => {
    let live = true;
    setFound(null);
    resolveWorkspacePath(slug, path)
      .then((r) => live && setFound(r))
      .catch(() => live && setFound({ status: "here", slug, path, workspace_id: null }));
    return () => {
      live = false;
    };
  }, [slug, path]);
  return found;
}
