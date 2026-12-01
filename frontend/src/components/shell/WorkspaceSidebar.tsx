import { PersonaMenu } from "../PersonaMenu";
import { Sidebar, SectionRail, type SectionNavProps } from "../Sidebar";
import { AgentsSidebarList } from "../AgentsSection";
import { ChatsSidebarList } from "../ChatsSectionParts";
import { IQSidebar } from "../IQMain";
import { LiveSidebarList } from "../LiveSectionParts";
import { StepsSidebarSlot } from "../steps/StepsSectionParts";
import { WorkflowsSidebarSlot } from "../WorkflowsSectionParts";
import { WorkspacesSidebarList } from "../WorkspacesSectionParts";
import { Z_INDEX } from "../../lib/constants";
import { streamStore } from "../../lib/streamStore";
import type { NavStyle } from "../../lib/useSidebarNavStyle";
import type { Workspace } from "./useWorkspace";
import type { WorkspaceActions } from "./workspaceActions";

interface Props {
  w: Workspace;
  actions: WorkspaceActions;
  nav: SectionNavProps;
  navStyle: NavStyle;
}

// The workspace's navigation: the standalone rail on the home launcher, and the
// sidebar, which on phones is an off-canvas drawer behind a scrim.
export function WorkspaceSidebar({ w, actions, nav, navStyle }: Props) {
  const { atHome, narrow, mobileNavOpen, closeMobileNav, shell } = w;
  return (
    <>
      {atHome && navStyle === "rail" && !narrow && (
        <SectionRail
          {...nav}
          footer={<PersonaMenu collapsed onOpenSettings={() => shell.openSettings()} onOpenArchive={shell.openArchive} />}
        />
      )}
      {/* Scrim behind the mobile drawer. Kept mounted so it can cross-fade, and
          click-through disabled while the drawer is closed. */}
      {narrow && (
        <div
          className={`fixed inset-0 bg-black/40 transition-opacity duration-200 ${Z_INDEX.SIDEBAR} ${
            mobileNavOpen ? "opacity-100" : "pointer-events-none opacity-0"
          }`}
          aria-hidden="true"
          onClick={closeMobileNav}
        />
      )}
      {/* On phones the sidebar is an off-canvas drawer sliding over the main
          pane, including at home, where it replaces the standalone section
          rail so there's a single navigation affordance. It sits after the
          scrim so it paints above it at the same stacking tier, and goes inert
          while closed to stay out of the tab order. Wider viewports keep the
          sidebar in the flex flow, hence the transparent `contents` wrapper. */}
      {(narrow || !atHome) && (
        <div
          className={
            narrow
              ? `fixed inset-y-0 left-0 flex bg-bg transition-transform duration-200 ${Z_INDEX.SIDEBAR} ${
                  mobileNavOpen ? "translate-x-0" : "-translate-x-full"
                }`
              : "contents"
          }
          inert={narrow && !mobileNavOpen}
        >
          <WorkspaceSidebarPanel w={w} actions={actions} nav={nav} />
        </div>
      )}
    </>
  );
}

function WorkspaceSidebarPanel({ w, actions, nav }: Omit<Props, "navStyle">) {
  const { topics, chats, ws, live, agents, workflows, steps, reminders, activeSection, shell } = w;
  return (
    <Sidebar
      nav={nav}
      topics={topics}
      streamingTopicIds={streamStore.streamingIds("topic")}
      reminders={reminders}
      slots={{
        chats: (
          <ChatsSidebarList
            controller={chats}
            streamingIds={streamStore.streamingIds("chat")}
            reminderChatIds={reminders.reminderChatIds}
            onOpenReminder={(chat) => reminders.setSidebarReminder({ container: "chat", id: chat.id })}
          />
        ),
        workspaces: <WorkspacesSidebarList controller={ws} />,
        live: <LiveSidebarList controller={live} />,
        agents: <AgentsSidebarList controller={agents} onOverview={() => void actions.changeMode("agents")} />,
        workflows: (
          <WorkflowsSidebarSlot controller={workflows} onOverview={() => void actions.changeMode("workflows")} />
        ),
        steps: <StepsSidebarSlot controller={steps} onOverview={() => void actions.changeMode("steps")} />,
        iq: <IQSidebar />,
        plugin: activeSection ? <activeSection.Sidebar host={w.plugins.sectionHost} /> : null,
      }}
      collapsed={!w.narrow && w.sidebarCollapsed}
      onToggleCollapsed={() => w.setSidebarCollapsed((v) => !v)}
      onOpenGlobalSettings={() => shell.openSettings()}
      onOpenArchive={shell.openArchive}
      onManageCollections={() => shell.openSettings("collections")}
      narrow={w.narrow}
      onClose={w.closeMobileNav}
    />
  );
}
