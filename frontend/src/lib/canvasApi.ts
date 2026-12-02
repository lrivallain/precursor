import { call, httpError } from "./apiClient";
import { canvasRawUrl, type CanvasRef } from "./canvas";

// The canvas workspace's id never changes once made; ask once per page.
let workspaceId: Promise<number> | null = null;

export function canvasWorkspaceId(): Promise<number> {
  workspaceId ??= call("GET /api/canvas/workspace").then((ws) => ws.id);
  workspaceId.catch(() => {
    workspaceId = null;
  });
  return workspaceId;
}

/** A canvas's source text, fresh from disk (`version` busts the HTTP cache). */
export async function fetchCanvasSource(
  ref: Pick<CanvasRef, "slug" | "path">,
  version: number,
): Promise<string> {
  const res = await fetch(canvasRawUrl(ref, version));
  if (!res.ok) throw await httpError(res);
  return res.text();
}

/** Save a canvas's source where it was found (its workspace, once moved). */
export async function saveCanvasSource(
  ref: Pick<CanvasRef, "path" | "workspaceId">,
  content: string,
): Promise<void> {
  const id = ref.workspaceId ?? (await canvasWorkspaceId());
  await call("PUT /api/workspaces/{workspace_id}/file", {
    path: { workspace_id: id },
    query: { path: ref.path },
    body: { content },
  });
}

/** Name a canvas folder in the Files tree; `null` goes back to its conversation's title. */
export async function setCanvasFolderName(folder: string, name: string | null): Promise<void> {
  await call("PUT /api/canvas/folders/{folder}/name", { path: { folder }, body: { name } });
}
