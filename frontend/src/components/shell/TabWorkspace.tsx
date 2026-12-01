import { useEffect, useState } from "react";
import { QuickActions } from "../QuickActions";
import type { SectionNavProps } from "../Sidebar";
import { Emitter } from "../../lib/externalStore";
import { MessageJumpContext } from "../../lib/messageJump";
import { useIsActiveTab } from "../../lib/tabContext";
import { getTabsStore } from "../../lib/tabsStore";
import { useSidebarNavStyle } from "../../lib/useSidebarNavStyle";
import { useWorkspace } from "./useWorkspace";
import { bindActions } from "./workspaceActions";
import { useWorkspaceHandle } from "./workspaceHandle";
import { WorkspaceModals } from "./WorkspaceModals";
import { WorkspacePane } from "./WorkspacePane";
import { WorkspaceSidebar } from "./WorkspaceSidebar";

/**
 * One view of the app: its section, selection, sidebar and main pane, driven
 * by the route source it is rendered in. It registers with
 * `workspaceRegistry` so the app shell reaches it while it is active.
 */
export function TabWorkspace({ tabId }: { tabId: string }) {
  const w = useWorkspace();
  const actions = bindActions(w);
  const [jumps] = useState(() => new Emitter());
  useWorkspaceHandle(tabId, w, actions, jumps);
  // The tab bar's title and status dot, kept while the tab is hidden.
  const viewed = w.currentlyViewed();
  const [kind, id, title] = [viewed?.kind, viewed?.id, w.pageTitle];
  useEffect(() => {
    getTabsStore().report(tabId, title, kind && id != null ? { kind, id } : null);
  }, [tabId, title, kind, id]);
  // Vertical-nav choice, shared with the sidebar. Drives whether the home
  // launcher also shows the standalone rail ("tabs" has no standalone form).
  const [navStyle] = useSidebarNavStyle();
  const { atHome, sidebarMode, shell, activeSection } = w;
  const focused = useIsActiveTab();

  // The section navigation the sidebar and the home launcher's rail share.
  const nav: SectionNavProps = {
    mode: sidebarMode,
    atHome,
    onGoHome: actions.goHome,
    onOpenPalette: shell.openPalette,
    onModeChange: actions.changeMode,
    onNew: actions.handleNew,
    unreadByMode: w.unreadByMode,
    liveEnabled: w.liveEnabled,
    pluginSections: shell.enabledSections,
  };

  // `contents` keeps the sidebar and main pane in the pane's flex row while
  // the section class scopes `--section-accent` to this workspace.
  const view = (
    <MessageJumpContext.Provider value={jumps}>
      <div className={atHome ? "contents" : `contents section-${sidebarMode}`}>
        {/* A fixed overlay: only the focused pane's, so two panes don't stack two. */}
        {focused && (w.settings?.show_quick_actions ?? true) && (
          <QuickActions
            agentsEnabled={w.agentsEnabled}
            liveEnabled={w.liveEnabled}
            current={atHome ? null : sidebarMode}
            onCreate={(mode) => {
              void w.live.confirmLeaveRecording().then((allowed) => {
                if (!allowed) return;
                w.closeMobileNav();
                actions.startNewFromHome(mode);
              });
            }}
          />
        )}
        <WorkspaceSidebar w={w} actions={actions} nav={nav} navStyle={navStyle} />
        <WorkspacePane w={w} actions={actions} navStyle={navStyle} />
        <WorkspaceModals w={w} actions={actions} />
      </div>
    </MessageJumpContext.Provider>
  );

  // A section's sidebar and main pane sit in different subtrees, so its own
  // context provider (when it has one) wraps the whole workspace.
  const SectionProvider = activeSection?.Provider;
  return SectionProvider ? <SectionProvider host={w.plugins.sectionHost}>{view}</SectionProvider> : view;
}
