import { useEffect, useRef, useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { SidebarMode } from "../components/Sidebar";
import {
  parseAppRoute,
  workflowUrl,
  type AppRoute,
} from "./routes";
import { useRouteSource } from "./useRoute";
import { useWorkflowCollection } from "./useWorkflowCollection";

export type WorkflowEditor = { id: number | null } | null;

// Shell state the workflows section reads or drives.
export interface WorkflowsControllerDeps {
  sidebarMode: SidebarMode;
  atHome: boolean;
  settingsReady: boolean;
  agentsEnabled: boolean;
  setSidebarMode: Dispatch<SetStateAction<SidebarMode>>;
  setAtHome: Dispatch<SetStateAction<boolean>>;
  closeWsRoute: () => void;
  closeMobileNav: () => void;
  confirmLeaveRecording: () => Promise<boolean>;
}

export interface WorkflowsController {
  activeWorkflowId: number | null;
  activeWorkflowRunSeg: string | null;
  setActiveWorkflowRunSeg: Dispatch<SetStateAction<string | null>>;
  workflowEditor: WorkflowEditor;
  setWorkflowEditor: Dispatch<SetStateAction<WorkflowEditor>>;
  workflowCollection: ReturnType<typeof useWorkflowCollection>;
  // Settings-derived flags, passed through so the section components read them
  // from one place.
  settingsReady: boolean;
  agentsEnabled: boolean;
  openWorkflow: (id: number | null) => Promise<void>;
  editWorkflow: (id: number | null) => void;
  refreshWorkflows: () => void;
  syncFromRoute: (r: AppRoute) => void;
  enterOverview: () => void;
  startNew: () => void;
}

export function useWorkflowsController(deps: WorkflowsControllerDeps): WorkflowsController {
  const route = useRouteSource();
  const {
    sidebarMode,
    atHome,
    settingsReady,
    agentsEnabled,
    setSidebarMode,
    setAtHome,
    closeWsRoute,
    closeMobileNav,
    confirmLeaveRecording,
  } = deps;

  // Selection and editor state are shared by the workflow sidebar and main pane.
  const [activeWorkflowId, setActiveWorkflowId] = useState<number | null>(
    () => parseAppRoute(route.location()).workflowRef,
  );
  // The run segment shown in the URL (`/run/<n|latest>`). Owned here so the
  // workflow URL effect can write it; kept in sync with the detail view's
  // selected run via onRunChange below.
  const [activeWorkflowRunSeg, setActiveWorkflowRunSeg] = useState<string | null>(
    () => parseAppRoute(route.location()).workflowRunRef,
  );
  const [workflowEditor, setWorkflowEditor] = useState<WorkflowEditor>(null);

  const workflowCollection = useWorkflowCollection(
    agentsEnabled && sidebarMode === "workflows" && !atHome,
  );

  // Editors are transient; returning to a section never revives an old draft.
  useEffect(() => {
    if (sidebarMode !== "workflows") setWorkflowEditor(null);
  }, [sidebarMode]);

  // activeWorkflowId (+ run seg) -> /workflows/<id>[/run/<n|latest>] (or
  // /workflows for the gallery). A workflow id change is a navigation (pushState
  // so Back returns to the gallery / previous workflow); a run-seg-only change
  // is a refinement of the same view (replaceState so auto-advancing runs don't
  // spam history).
  const prevWorkflowIdRef = useRef<number | null>(activeWorkflowId);
  useEffect(() => {
    if (atHome) return;
    if (sidebarMode !== "workflows") return;
    const target = workflowUrl(activeWorkflowId, activeWorkflowRunSeg);
    if (route.location().pathname !== target) {
      const idChanged = prevWorkflowIdRef.current !== activeWorkflowId;
      route.navigate(target, { replace: !idChanged });
    }
    prevWorkflowIdRef.current = activeWorkflowId;
  }, [route, activeWorkflowId, activeWorkflowRunSeg, sidebarMode, atHome]);

  async function openWorkflow(id: number | null): Promise<void> {
    if (!(await confirmLeaveRecording())) return;
    setAtHome(false);
    closeWsRoute();
    setWorkflowEditor(null);
    setActiveWorkflowId(id);
    setActiveWorkflowRunSeg(null);
    setSidebarMode("workflows");
    closeMobileNav();
    const target = workflowUrl(id);
    if (route.location().pathname !== target) route.navigate(target);
  }

  // Open the builder for a workflow (or a new one when `id` is null).
  function editWorkflow(id: number | null): void {
    setWorkflowEditor({ id });
    closeMobileNav();
  }

  // Re-fetch the shared list (e.g. after a restore). A no-op while the section
  // is off screen: entering it reloads anyway.
  function refreshWorkflows(): void {
    void workflowCollection.reload();
  }

  // The workflows branch of App's mount + back/forward URL sync.
  function syncFromRoute(r: AppRoute): void {
    setActiveWorkflowId(r.workflowRef);
    setActiveWorkflowRunSeg(r.workflowRunRef);
  }

  // Section navigation always opens the Workflows gallery.
  function enterOverview(): void {
    setActiveWorkflowId(null);
    setActiveWorkflowRunSeg(null);
    setWorkflowEditor(null);
  }

  // Drop the selection and open the builder on a new workflow.
  function startNew(): void {
    setActiveWorkflowId(null);
    setActiveWorkflowRunSeg(null);
    setWorkflowEditor({ id: null });
  }

  return {
    activeWorkflowId,
    activeWorkflowRunSeg,
    setActiveWorkflowRunSeg,
    workflowEditor,
    setWorkflowEditor,
    workflowCollection,
    settingsReady,
    agentsEnabled,
    openWorkflow,
    editWorkflow,
    refreshWorkflows,
    syncFromRoute,
    enterOverview,
    startNew,
  };
}
