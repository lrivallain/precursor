import { useCallback, useEffect, useRef, useState } from "react";
import {
  FolderRequests,
  foldersTo,
  satelliteFilesApi,
  type SatelliteDirEntry,
} from "./satelliteFiles";

/** One folder of a satellite as the tree has it: listed on demand, one level. */
export interface SatelliteFolder {
  entries: SatelliteDirEntry[] | null; // null while it loads
  truncated: boolean;
  error: string | null;
}

export interface SatelliteTree {
  roots: string[] | null;
  rootsError: string | null;
  folders: Record<string, SatelliteFolder>;
  expanded: ReadonlySet<string>;
  toggle: (dir: string) => void;
  reload: () => void;
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** A satellite's shared folders, each listed the first time it is opened. */
export function useSatelliteTree(name: string, openFile: string | null): SatelliteTree {
  const [roots, setRoots] = useState<string[] | null>(null);
  const [rootsError, setRootsError] = useState<string | null>(null);
  const [folders, setFolders] = useState<Record<string, SatelliteFolder>>({});
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [generation, setGeneration] = useState(0);
  const requests = useRef(new FolderRequests());

  const load = useCallback(
    (dir: string) => {
      const tree = requests.current.begin(dir);
      if (tree === null) return;
      setFolders((f) => ({ ...f, [dir]: { entries: null, truncated: false, error: null } }));
      // An answer for a tree a Reload replaced is dropped, not written over the new one.
      satelliteFilesApi.listDir(name, dir).then(
        (read) => {
          if (!requests.current.isCurrent(tree)) return;
          setFolders((f) => ({
            ...f,
            [dir]: { entries: read.entries, truncated: read.truncated, error: null },
          }));
        },
        (err: unknown) => {
          if (!requests.current.isCurrent(tree)) return;
          requests.current.failed(tree, dir);
          setFolders((f) => ({ ...f, [dir]: { entries: [], truncated: false, error: message(err) } }));
        },
      );
    },
    [name],
  );

  useEffect(() => {
    let live = true;
    requests.current.reset();
    setRoots(null);
    setRootsError(null);
    setFolders({});
    satelliteFilesApi.roots(name).then(
      (read) => {
        if (!live) return;
        const paths = read.roots.map((r) => r.path);
        setRoots(paths);
        // Open the folders down to the file the link names, or the only root.
        const root = openFile ? paths.find((p) => foldersTo(p, openFile).length > 0) : undefined;
        const open = root && openFile ? foldersTo(root, openFile) : paths.length === 1 ? paths : [];
        setExpanded(new Set(open));
        open.forEach(load);
      },
      (err: unknown) => live && setRootsError(message(err)),
    );
    return () => {
      live = false;
    };
    // The open file only matters when the tree is (re)built.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name, generation, load]);

  const toggle = useCallback(
    (dir: string) => {
      const opening = !expanded.has(dir);
      const next = new Set(expanded);
      if (opening) next.add(dir);
      else next.delete(dir);
      setExpanded(next);
      if (opening) load(dir);
    },
    [expanded, load],
  );

  const reload = useCallback(() => setGeneration((g) => g + 1), []);
  return { roots, rootsError, folders, expanded, toggle, reload };
}
