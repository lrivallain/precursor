import { EmptyHero } from "./EmptyHero";
import { WorkspaceList } from "./WorkspaceList";
import { CreateWorkspaceModal } from "./CreateWorkspaceModal";
import { WorkspaceView } from "./WorkspaceView";
import { MissingFolderBanner } from "./WorkspaceFolder";
import { SatelliteFilesView } from "./SatelliteFilesView";
import { SatelliteList } from "./SatelliteList";
import { SATELLITE_SLUG } from "../lib/satelliteFiles";
import type { WorkspacesController } from "../lib/useWorkspacesController";
import { useWorkspaceChanges } from "../lib/workspaceChanges";

// The workspaces section's pieces of the app shell. Each one renders into a
// slot App owns (header, main pane, modal layer, sidebar) and reads its state
// from the workspaces controller.

// The shared header's workspaces branch.
export function WorkspacesHeader({ controller }: { controller: WorkspacesController }) {
  const { activeWorkspace, activeSatellite } = controller;
  return (
    <span className="truncate font-medium min-w-0 flex-1">
      {activeSatellite ? `${activeSatellite} (satellite)` : activeWorkspace ? activeWorkspace.name : "Workspaces"}
    </span>
  );
}

// The main pane's workspaces branch.
export function WorkspacesMain({ controller }: { controller: WorkspacesController }) {
  const {
    workspaces,
    activeWorkspace,
    workspaceInitialPath,
    navigateWorkspace,
    loadWorkspaces,
    setActiveWorkspaceId,
  } = controller;
  // A workspace moved to another folder: its row changed, its id didn't.
  useWorkspaceChanges(() => void loadWorkspaces());
  if (controller.wsRoute.slug === SATELLITE_SLUG) {
    if (!controller.activeSatellite) return <EmptyHero label="Pick a satellite in the sidebar." />;
    return <SatelliteFilesView key={controller.activeSatellite} name={controller.activeSatellite} />;
  }
  return workspaces === null ? (
    <EmptyHero label="Loading workspaces…" />
  ) : activeWorkspace ? (
    <div className="h-full flex flex-col">
      <MissingFolderBanner workspace={activeWorkspace} />
      <div className="flex-1 min-h-0">
        <WorkspaceView
          // A new folder is a new tree: start over on it.
          key={`${activeWorkspace.id}:${activeWorkspace.path ?? ""}:${activeWorkspace.subdir ?? ""}`}
          workspace={activeWorkspace}
          initialPath={workspaceInitialPath}
          onPathChange={(p) => navigateWorkspace(activeWorkspace.slug, p)}
          discussion={controller.wsRoute.discussion}
          onDiscussionChange={(d, p) => navigateWorkspace(activeWorkspace.slug, p, d)}
          onDeleted={async () => {
            const list = await loadWorkspaces();
            const next = list[0] ?? null;
            setActiveWorkspaceId(next?.id ?? null);
            navigateWorkspace(next?.slug ?? null, null);
          }}
        />
      </div>
    </div>
  ) : (
    <EmptyHero label="No workspaces yet." />
  );
}

// The create dialog, opened by the sidebar "+" in the Files section.
export function WorkspacesCreateModal({ controller }: { controller: WorkspacesController }) {
  const {
    createWorkspaceOpen,
    setCreateWorkspaceOpen,
    loadWorkspaces,
    setActiveWorkspaceId,
    navigateWorkspace,
  } = controller;
  if (!createWorkspaceOpen) return null;
  return (
    <CreateWorkspaceModal
      onClose={() => setCreateWorkspaceOpen(false)}
      onCreated={async (workspace) => {
        setCreateWorkspaceOpen(false);
        await loadWorkspaces();
        setActiveWorkspaceId(workspace.id);
        navigateWorkspace(workspace.slug, null);
      }}
    />
  );
}

// The sidebar's workspaces slot. Named apart from `WorkspaceList`, the list it
// wraps.
export function WorkspacesSidebarList({ controller }: { controller: WorkspacesController }) {
  const { workspaces, activeWorkspaceId, handleSelectWorkspace } = controller;
  return (
    <WorkspaceList
      workspaces={workspaces}
      activeId={controller.activeSatellite ? null : activeWorkspaceId}
      onSelect={handleSelectWorkspace}
      satellites={
        <SatelliteList active={controller.activeSatellite} onSelect={controller.handleSelectSatellite} />
      }
    />
  );
}
