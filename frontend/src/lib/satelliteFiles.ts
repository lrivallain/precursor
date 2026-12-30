import { call } from "./apiClient";
import { ListResourceStore, useStoreVersion } from "./externalStore";
import type * as Api from "./generated/apiTypes";

/** A satellite's shared folders in Files (#703): read only, read on demand. */

export type SatelliteFilesItem = Api.SatelliteFilesItem;
export type SatelliteDirEntry = Api.SatelliteDirEntry;
export type SatelliteFileRead = Api.SatelliteFileRead;

/** The `/ws/<slug>` segment a satellite is opened under: no workspace slug has a `~`. */
export const SATELLITE_SLUG = "~satellite";

const BASE = "/api/satellite-files";

export const satelliteFilesApi = {
  list: () => call("GET /api/satellite-files"),
  roots: (name: string) => call("GET /api/satellite-files/{name}/roots", { path: { name } }),
  listDir: (name: string, path: string) =>
    call("GET /api/satellite-files/{name}/list", { path: { name }, query: { path } }),
  read: (name: string, path: string) =>
    call("GET /api/satellite-files/{name}/read", { path: { name }, query: { path } }),
};

/** A file's bytes as the browser fetches them (an image, a PDF, a sandboxed page). */
export function satelliteRawUrl(name: string, path: string, download = false): string {
  const query = new URLSearchParams({ path });
  if (download) query.set("download", "true");
  return `${BASE}/${encodeURIComponent(name)}/raw?${query.toString()}`;
}

/** `/ws/~satellite/<name>`, with the open file as `?path=`. */
export function satelliteFilesUrl(name: string, filePath: string | null): string {
  const url = `/ws/${SATELLITE_SLUG}/${encodeURIComponent(name)}`;
  return filePath ? `${url}?path=${encodeURIComponent(filePath)}` : url;
}

/** The separator a satellite's paths use: a Windows satellite's are `C:\…`. */
export function separatorOf(path: string): "/" | "\\" {
  return path.includes("\\") && !path.includes("/") ? "\\" : "/";
}

/** ``dir`` joined with ``name``, in the satellite's own separator. */
export function childPath(dir: string, name: string): string {
  const sep = separatorOf(dir);
  return dir.endsWith(sep) ? `${dir}${name}` : `${dir}${sep}${name}`;
}

/** The folders between ``root`` and ``file`` (``root`` itself first), to open on a deep link. */
export function foldersTo(root: string, file: string): string[] {
  const sep = separatorOf(root);
  const prefix = root.endsWith(sep) ? root : `${root}${sep}`; // "/" and "C:\\" end with it
  if (!file.startsWith(prefix)) return [];
  const folders = [root];
  for (const part of file.slice(prefix.length).split(sep).slice(0, -1)) {
    folders.push(childPath(folders[folders.length - 1], part));
  }
  return folders;
}

/** The last segment of a satellite path. */
export function baseName(path: string): string {
  const parts = path.split(separatorOf(path)).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/** Which folder listings belong to the tree on screen; a Reload starts a new tree. */
export class FolderRequests {
  private tree = new Set<string>();

  /** The tree a listing of ``dir`` belongs to; null when it is already asked for. */
  begin(dir: string): ReadonlySet<string> | null {
    if (this.tree.has(dir)) return null;
    this.tree.add(dir);
    return this.tree;
  }

  /** Whether an answer for ``tree`` still belongs on screen (else it is dropped). */
  isCurrent(tree: ReadonlySet<string>): boolean {
    return tree === this.tree;
  }

  /** A listing failed: opening the folder again asks again. */
  failed(tree: ReadonlySet<string>, dir: string): void {
    if (tree === this.tree) this.tree.delete(dir);
  }

  reset(): void {
    this.tree = new Set();
  }
}

class SatelliteListStore extends ListResourceStore<SatelliteFilesItem> {
  protected readonly label = "satellites";

  protected fetchAll(): Promise<SatelliteFilesItem[]> {
    return satelliteFilesApi.list();
  }
}

/** The paired satellites whose tools are on; refreshed by whoever shows them. */
export const satelliteListStore = new SatelliteListStore();

export function useSatellites(): SatelliteFilesItem[] {
  useStoreVersion(satelliteListStore);
  return satelliteListStore.all();
}
