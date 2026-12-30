import { ArrowLeft, ChevronDown, ChevronRight, File, Folder, RefreshCw } from "lucide-react";
import { baseName, childPath, satelliteFilesUrl } from "../lib/satelliteFiles";
import { useIsNarrow } from "../lib/useMediaQuery";
import { useResizableWidth } from "../lib/useResizableWidth";
import { useRoute, useRouteSource } from "../lib/useRoute";
import { useSatelliteTree, type SatelliteTree } from "../lib/useSatelliteTree";
import { ResizeHandle } from "./ResizeHandle";
import { SatelliteFilePreview } from "./SatelliteFilePreview";

/** A satellite's shared folders in Files (#703): browsed and read, never written. */
export function SatelliteFilesView({ name }: { name: string }) {
  const route = useRouteSource();
  const loc = useRoute();
  const openFile = new URLSearchParams(loc.search).get("path");
  const tree = useSatelliteTree(name, openFile);
  const { width, onMouseDown } = useResizableWidth({
    storageKey: "precursor.satelliteFiles.treeWidth",
    defaultWidth: 280,
    min: 180,
    max: 600,
  });
  const open = (path: string | null) =>
    route.navigate(satelliteFilesUrl(name, path), { replace: true });
  // On a phone the folders and the file can't share the screen: a list, then
  // the file with a way back, as in a workspace.
  const narrow = useIsNarrow();
  const showTree = !narrow || !openFile;
  const showFile = !narrow || !!openFile;

  return (
    <div className="flex h-full min-h-0">
      <div
        className={`relative flex flex-col border-r border-border ${showTree ? "" : "hidden"} ${narrow ? "flex-1" : "shrink-0"}`}
        style={narrow ? undefined : { width }}
      >
        {!narrow && <ResizeHandle onMouseDown={onMouseDown} side="right" />}
        <div className="flex items-center gap-2 border-b border-border px-3 py-1.5 text-xs">
          <span className="flex-1 truncate font-medium">Shared by {name}</span>
          <button
            type="button"
            onClick={tree.reload}
            className="text-muted hover:text-fg"
            aria-label="Read the folders again"
            data-tooltip="Read the folders again"
          >
            <RefreshCw size={12} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto py-1 text-sm">
          <Roots tree={tree} selected={openFile} onOpen={open} />
        </div>
      </div>
      <div className={`flex min-w-0 flex-1 flex-col ${showFile ? "" : "hidden"}`}>
        {narrow && openFile && (
          <button
            type="button"
            onClick={() => open(null)}
            className="flex items-center gap-1 border-b border-border px-3 py-1.5 text-left text-xs text-accent"
          >
            <ArrowLeft size={12} aria-hidden="true" /> Folders
          </button>
        )}
        {openFile ? (
          <SatelliteFilePreview name={name} path={openFile} />
        ) : (
          <p className="p-6 text-sm text-muted">
            Pick a file. These are {name}&apos;s own folders, read on demand while it is
            connected; nothing here can be changed from the gateway.
          </p>
        )}
      </div>
    </div>
  );
}

function Roots({
  tree,
  selected,
  onOpen,
}: {
  tree: SatelliteTree;
  selected: string | null;
  onOpen: (path: string) => void;
}) {
  if (tree.rootsError) return <p className="px-3 py-2 text-xs text-red-500">{tree.rootsError}</p>;
  if (tree.roots === null) return <p className="px-3 py-2 text-xs text-muted">Asking the satellite…</p>;
  if (tree.roots.length === 0) {
    return (
      <p className="px-3 py-2 text-xs text-muted">
        This satellite shares no folder yet: choose some in its own area (This satellite).
      </p>
    );
  }
  return (
    <ul>
      {tree.roots.map((root) => (
        <FolderRow key={root} tree={tree} dir={root} label={root} depth={0} selected={selected} onOpen={onOpen} />
      ))}
    </ul>
  );
}

function FolderRow({
  tree,
  dir,
  label,
  depth,
  selected,
  onOpen,
}: {
  tree: SatelliteTree;
  dir: string;
  label: string;
  depth: number;
  selected: string | null;
  onOpen: (path: string) => void;
}) {
  const isOpen = tree.expanded.has(dir);
  const folder = tree.folders[dir];
  const pad = { paddingLeft: 8 + depth * 14 };
  return (
    <li>
      <button
        type="button"
        onClick={() => tree.toggle(dir)}
        aria-expanded={isOpen}
        className="flex w-full items-center gap-1 py-0.5 pr-2 text-left hover:bg-surface"
        style={pad}
      >
        {isOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        <Folder size={13} className="shrink-0 text-accent" />
        <span className="truncate" data-tooltip={dir}>
          {label}
        </span>
      </button>
      {isOpen && (
        <ul>
          {folder?.entries === null && <Note depth={depth + 1}>Reading…</Note>}
          {folder?.error && <Note depth={depth + 1} error>{folder.error}</Note>}
          {folder?.entries?.map((entry) => {
            const path = childPath(dir, entry.name);
            return entry.type === "dir" ? (
              <FolderRow key={path} tree={tree} dir={path} label={entry.name} depth={depth + 1} selected={selected} onOpen={onOpen} />
            ) : (
              <FileRow key={path} path={path} depth={depth + 1} selected={selected === path} onOpen={onOpen} />
            );
          })}
          {folder?.truncated && <Note depth={depth + 1}>Only the first 500 entries.</Note>}
        </ul>
      )}
    </li>
  );
}

function FileRow({
  path,
  depth,
  selected,
  onOpen,
}: {
  path: string;
  depth: number;
  selected: boolean;
  onOpen: (path: string) => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(path)}
        className={`flex w-full items-center gap-1 py-0.5 pr-2 text-left ${selected ? "section-selected" : "hover:bg-surface"}`}
        style={{ paddingLeft: 20 + depth * 14 }}
      >
        <File size={13} className="shrink-0 text-muted" />
        <span className="truncate">{baseName(path)}</span>
      </button>
    </li>
  );
}

function Note({ depth, error, children }: { depth: number; error?: boolean; children: React.ReactNode }) {
  return (
    <li className={`py-0.5 text-[11px] ${error ? "text-red-500" : "text-muted"}`} style={{ paddingLeft: 20 + depth * 14 }}>
      {children}
    </li>
  );
}
