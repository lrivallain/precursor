import { useEffect, useState } from "react";
import {
  ClipboardCopy,
  Download,
  FilePlus2,
  FileText,
  FolderPlus,
  MessageSquare,
  MoreHorizontal,
  Pencil,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { ContextMenu } from "./ContextMenu";
import type { ContextMenuItem } from "./ContextMenu";
import { moveToWorkspaceItem } from "./MoveToWorkspaceDialog";
import { openInTabItems } from "./tabs/openInNewTab";
import { workspaceRawUrl } from "../lib/api";
import { nodeTitle } from "../lib/canvasFolders";
import {
  NO_EDIT,
  acknowledgeEdit,
  editRequestFor,
  fileTreeActions,
  isMenuKey,
  menuAnchor,
  renameLabel,
  requestEdit,
} from "../lib/fileTreeMenu";
import type { FileTreeAction, FileTreeMenuContext } from "../lib/fileTreeMenu";
import { workspaceUrl } from "../lib/routes";
import { openChatById, openTopic } from "../lib/sideChats";
import type { Workspace, WorkspaceFileNode } from "../lib/types";
import type { MoveAwayHandlers } from "../lib/workspaceRedirects";

/** What the row menu's actions do; the tree and the workspace view fill them in. */
export interface FileTreeMenuHandlers {
  open: (path: string) => void;
  create: (kind: "file" | "folder", parent: string) => void;
  rename: (node: WorkspaceFileNode) => void;
  resetName: (node: WorkspaceFileNode) => void;
  move: (node: WorkspaceFileNode) => void;
  copyPath?: (path: string) => unknown;
  remove: (node: WorkspaceFileNode) => void;
}

export interface FileTreeMenuScope extends FileTreeMenuContext {
  /** The workspace's slug, for the tab and download links; null when unknown. */
  slug: string | null;
}

function downloadFile(url: string, name: string): void {
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function openConversation(node: WorkspaceFileNode): void {
  const conversation = node.conversation;
  if (conversation?.kind === "topic") openTopic(conversation.id);
  else if (conversation) void openChatById(conversation.id);
}

type ItemsOf = (node: WorkspaceFileNode, scope: FileTreeMenuScope, h: FileTreeMenuHandlers) => ContextMenuItem[];

const one = (item: ContextMenuItem) => [item];

// Each action's menu rows (none when it can't run here).
const ACTION_ITEMS: Record<FileTreeAction, ItemsOf> = {
  open: (node, _, h) => one({ label: "Open", icon: FileText, onSelect: () => h.open(node.path) }),
  "open-tab": (node, { slug }) => (slug ? openInTabItems(workspaceUrl(slug, node.path)) : []),
  "new-file": (node, _, h) => one({ label: "New file here", icon: FilePlus2, onSelect: () => h.create("file", node.path) }),
  "new-folder": (node, _, h) => one({ label: "New folder here", icon: FolderPlus, onSelect: () => h.create("folder", node.path) }),
  "open-conversation": (node) =>
    one({ label: `Open the ${node.conversation?.kind ?? "conversation"}`, icon: MessageSquare, onSelect: () => openConversation(node) }),
  rename: (node, scope, h) => one({ label: renameLabel(node, scope.canvas), icon: Pencil, onSelect: () => h.rename(node) }),
  "reset-name": (node, _, h) =>
    one({ label: node.conversation ? "Use the conversation's title" : "Clear the name", icon: RotateCcw, onSelect: () => h.resetName(node) }),
  move: (node, _, h) => one(moveToWorkspaceItem(() => h.move(node))),
  download: (node, { slug }) =>
    slug ? one({ label: "Download", icon: Download, onSelect: () => downloadFile(workspaceRawUrl(slug, node.path), node.name) }) : [],
  "copy-path": (node, _, { copyPath }) =>
    copyPath ? one({ label: "Copy path", icon: ClipboardCopy, onSelect: () => void copyPath(node.path) }) : [],
  delete: (node, _, h) => one({ label: "Delete", icon: Trash2, danger: true, onSelect: () => h.remove(node) }),
};

/** Every action a file or folder row offers (#559), in menu order. */
export function fileTreeMenuItems(
  node: WorkspaceFileNode,
  scope: FileTreeMenuScope,
  handlers: FileTreeMenuHandlers,
): ContextMenuItem[] {
  return fileTreeActions(node, scope).flatMap((action) => ACTION_ITEMS[action](node, scope, handlers));
}

/** An open row menu: the row it belongs to and where it opened. */
export interface RowMenu {
  node: WorkspaceFileNode;
  x: number;
  y: number;
}

export function RowContextMenu({
  menu,
  scope,
  handlers,
  onClose,
}: {
  menu: RowMenu | null;
  scope: FileTreeMenuScope;
  handlers: FileTreeMenuHandlers;
  onClose: () => void;
}) {
  if (!menu) return null;
  const items = fileTreeMenuItems(menu.node, scope, handlers);
  return <ContextMenu x={menu.x} y={menu.y} label={nodeTitle(menu.node)} items={items} onClose={onClose} />;
}

/**
 * The ways a row opens its menu: a right click, Shift+F10 or the ContextMenu
 * key while it has focus, and the "⋯" button (touch screens have no right
 * click). Enter acts like a click.
 */
export function rowMenuProps(node: WorkspaceFileNode, open: (menu: RowMenu) => void, activate: () => void) {
  const at = (e: { clientX: number; clientY: number } | null, el: HTMLElement) =>
    open({ node, ...menuAnchor(e, el.getBoundingClientRect()) });
  return {
    tabIndex: 0,
    onContextMenu: (e: React.MouseEvent<HTMLElement>) => {
      e.preventDefault();
      at(e, e.currentTarget);
    },
    onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
      if (e.target !== e.currentTarget) return;
      if (isMenuKey(e)) {
        e.preventDefault();
        at(null, e.currentTarget);
      } else if (e.key === "Enter") {
        e.preventDefault();
        activate();
      }
    },
  };
}

/** The row's "⋯" button: shown on hover and focus, always on touch screens. */
export function RowMenuButton({ node, open }: { node: WorkspaceFileNode; open: (menu: RowMenu) => void }) {
  return (
    <button
      type="button"
      className="hover-reveal shrink-0 rounded p-0.5 text-muted opacity-0 transition-opacity hover:bg-bg hover:text-text focus-visible:opacity-100 group-hover:opacity-100 group-focus-visible:opacity-100"
      aria-label={`Actions for ${nodeTitle(node)}`}
      aria-haspopup="menu"
      data-tooltip="More actions"
      draggable={false}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        const rect = e.currentTarget.getBoundingClientRect();
        open({ node, x: rect.left, y: rect.bottom });
      }}
    >
      <MoreHorizontal size={13} />
    </button>
  );
}

/** What the tree hands the row menu: its workspace and the actions it wires. */
export interface RowMenuSource {
  workspace?: Pick<Workspace, "id" | "slug" | "hosts_canvases" | "hosts_definitions">;
  moveAway?: MoveAwayHandlers;
  onOpen: (path: string) => void;
  onStartCreate: (kind: "file" | "folder", parent: string) => void;
  onDeleteFile: (path: string) => unknown;
  onDeleteFolder: (path: string) => unknown;
  onCopyPath?: (path: string) => unknown;
  /** Names a canvas folder (null: back to its conversation's title). */
  nameFolder: (path: string, name: string | null) => Promise<void>;
}

/**
 * The row menu's state: which row's menu is open, the row whose title a
 * "Rename" turned into a field, and the row being moved to another workspace.
 */
export function useRowMenu(src: RowMenuSource) {
  const [menu, setMenu] = useState<RowMenu | null>(null);
  const [moving, setMoving] = useState<WorkspaceFileNode | null>(null);
  const [renaming, setRenaming] = useState(NO_EDIT);
  // The row's InlineTitle opened its field in this commit (child effects run
  // first): clear the request so it never replays.
  useEffect(() => {
    if (renaming.path) setRenaming(acknowledgeEdit);
  }, [renaming]);
  const { workspace, moveAway } = src;
  const scope: FileTreeMenuScope = {
    canvas: workspace?.hosts_canvases ?? false,
    definitions: workspace?.hosts_definitions ?? false,
    canMove: workspace !== undefined,
    slug: workspace?.slug ?? null,
  };
  const handlers: FileTreeMenuHandlers = {
    open: src.onOpen,
    create: src.onStartCreate,
    rename: (node) => setRenaming((r) => requestEdit(r, node.path)),
    resetName: (node) => void src.nameFolder(node.path, null),
    move: (node) => moveAway?.beforeMoveAway(node.path) !== false && setMoving(node),
    copyPath: src.onCopyPath,
    remove: (node) => void (node.type === "dir" ? src.onDeleteFolder(node.path) : src.onDeleteFile(node.path)),
  };
  return {
    menu,
    openMenu: setMenu,
    closeMenu: () => setMenu(null),
    scope,
    handlers,
    editRequest: (path: string) => editRequestFor(renaming, path),
    moving,
    closeMove: () => setMoving(null),
  };
}
