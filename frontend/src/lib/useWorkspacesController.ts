import { useCallback, useEffect, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { SidebarMode } from "../components/Sidebar";
import { api } from "./api";
import {
  parseWsRoute,
  workspaceUrl,
  type WsDiscussionRef,
  type WsRoute,
} from "./routes";
import { SATELLITE_SLUG, satelliteFilesUrl } from "./satelliteFiles";
import { useRouteSource } from "./useRoute";
import type { Workspace } from "./types";
import { workspaceFileUrl, type OpenWorkspaceFileDetail } from "./workspaceLink";
import { useWorkspaceChanges } from "./workspaceChanges";

// Shell state the workspaces section reads or drives. The workspace's once-registered
// `syncFromUrl` and the other sections' once-registered listeners keep the
// first render's `closeRoute` / `syncFromRoute`, so those only touch state
// setters.
export interface WorkspacesControllerDeps {
  sidebarMode: SidebarMode;
  setSidebarMode: Dispatch<SetStateAction<SidebarMode>>;
  closeMobileNav: () => void;
}

export interface WorkspacesController {
  workspaces: Workspace[] | null;
  activeWorkspaceId: number | null;
  setActiveWorkspaceId: Dispatch<SetStateAction<number | null>>;
  wsRoute: WsRoute;
  createWorkspaceOpen: boolean;
  setCreateWorkspaceOpen: Dispatch<SetStateAction<boolean>>;
  activeWorkspace: Workspace | null;
  workspaceInitialPath: string | null;
  loadWorkspaces: () => Promise<Workspace[]>;
  handleSelectWorkspace: (ws: Workspace) => void;
  /** The satellite whose shared folders are open in Files (#703), if any. */
  activeSatellite: string | null;
  handleSelectSatellite: (name: string) => void;
  /** `discussion` undefined keeps the open one while the workspace stays the same. */
  navigateWorkspace: (
    slug: string | null,
    filePath: string | null,
    discussion?: WsDiscussionRef | null,
  ) => void;
  // Stable: once-registered listeners (the workspace's `syncFromUrl`) hold the
  // first render's copy.
  closeRoute: () => void;
  syncFromRoute: () => void;
  /** `OPEN_WORKSPACE_FILE_EVENT`, routed here by the app shell when this view is active. */
  openFile: (detail: OpenWorkspaceFileDetail) => void;
  startNew: () => void;
}

export function useWorkspacesController(
  deps: WorkspacesControllerDeps,
): WorkspacesController {
  const route = useRouteSource();
  const { sidebarMode, setSidebarMode, closeMobileNav } = deps;

  const [wsRoute, setWsRoute] = useState<WsRoute>(() => parseWsRoute(route.location()));
  // Workspaces are loaded lazily when the user first enters workspaces mode.
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<number | null>(null);
  const [createWorkspaceOpen, setCreateWorkspaceOpen] = useState(false);

  // A fresh object per call, as each inline reset used to build: sharing one
  // constant would let React bail out of re-renders these used to trigger.
  const closeRoute = useCallback((): void => {
    setWsRoute({ open: false, slug: null, path: null, discussion: null });
  }, []);

  // Reflect the active workspace + open file in the URL so a reload returns to
  // the same place. replaceState keeps it as a single history entry.
  function navigateWorkspace(
    slug: string | null,
    filePath: string | null,
    discussion?: WsDiscussionRef | null,
  ): void {
    const next =
      discussion !== undefined ? discussion : slug === wsRoute.slug ? wsRoute.discussion : null;
    route.navigate(workspaceUrl(slug, filePath, next), { replace: true });
    setWsRoute({ open: true, slug, path: filePath, discussion: next });
  }

  const activeWorkspace =
    workspaces?.find((w) => w.id === activeWorkspaceId) ?? null;
  // The route path only applies to the workspace named in the URL.
  const workspaceInitialPath =
    activeWorkspace && activeWorkspace.slug === wsRoute.slug ? wsRoute.path : null;
  const activeSatellite = wsRoute.slug === SATELLITE_SLUG ? wsRoute.path : null;

  async function loadWorkspaces(): Promise<Workspace[]> {
    const list = await api.workspaces.list();
    setWorkspaces(list);
    return list;
  }

  // A workspace moved to another folder (#709), maybe from another tab: its row
  // changed, its id didn't. Here, not in the Files view: the list outlives it.
  useWorkspaceChanges(
    () => workspaces !== null,
    () => void loadWorkspaces(),
  );

  // Lazily load workspaces the first time the user enters that mode, then pick
  // an active one (honouring a slug from the URL, else the first).
  useEffect(() => {
    if (sidebarMode !== "workspaces" || workspaces !== null) return;
    void loadWorkspaces().then((list) => {
      if (list.length === 0) return;
      const fromRoute = wsRoute.slug
        ? list.find((w) => w.slug === wsRoute.slug)
        : undefined;
      setActiveWorkspaceId((id) => id ?? fromRoute?.id ?? list[0].id);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sidebarMode]);

  // A satellite's folders (#703) take the main pane; the workspace stays picked,
  // so Files comes back to it once the satellite is left.
  function handleSelectSatellite(name: string): void {
    closeMobileNav();
    route.navigate(satelliteFilesUrl(name, null), { replace: true });
    setWsRoute({ open: true, slug: SATELLITE_SLUG, path: name, discussion: null });
  }

  function handleSelectWorkspace(ws: Workspace): void {
    closeMobileNav();
    setActiveWorkspaceId(ws.id);
    navigateWorkspace(ws.slug, null);
  }

  // A workspace-file chip on a tool call (see lib/workspaceLink.ts) jumps from
  // the conversation straight to the file the assistant just wrote; the app
  // shell routes `OPEN_WORKSPACE_FILE_EVENT` here when this view is active. The
  // slug is resolved to a workspace id here because the lazy loader above only
  // consults the URL on a cold start: by the time a chip is clicked the list
  // is usually loaded and an active workspace already picked. pushState (not
  // replace) so Back returns to the discussion.
  function openFile({ slug, path, discussion, replace }: OpenWorkspaceFileDetail): void {
    void (async () => {
      const url = workspaceFileUrl(slug, path, discussion);
      if (url === null) return;
      const list = workspaces ?? (await loadWorkspaces());
      // A workspace made since the list was loaded (e.g. the built-in
      // Definitions one, created when a first summary template is saved).
      const target =
        list.find((w) => w.slug === slug) ??
        (workspaces ? (await loadWorkspaces()).find((w) => w.slug === slug) : undefined);
      if (!target) return;
      setActiveWorkspaceId(target.id);
      route.navigate(url, { replace });
      setWsRoute({ open: true, slug, path, discussion });
      setSidebarMode("workspaces");
    })();
  }

  // Adopt the workspace route from the current URL: App's mount + back/forward
  // sync, and entering the section once App has navigated to `/ws`.
  function syncFromRoute(): void {
    setWsRoute(parseWsRoute(route.location()));
  }

  // The sidebar "+" in workspaces mode opens the create dialog.
  function startNew(): void {
    setCreateWorkspaceOpen(true);
  }

  return {
    openFile,
    workspaces,
    activeWorkspaceId,
    setActiveWorkspaceId,
    wsRoute,
    createWorkspaceOpen,
    setCreateWorkspaceOpen,
    activeWorkspace,
    workspaceInitialPath,
    loadWorkspaces,
    handleSelectWorkspace,
    activeSatellite,
    handleSelectSatellite,
    navigateWorkspace,
    closeRoute,
    syncFromRoute,
    startNew,
  };
}
