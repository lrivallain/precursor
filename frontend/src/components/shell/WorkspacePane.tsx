import { Menu } from "lucide-react";
import { AgentRunErrorBanner, AgentsHeader, AgentsHomeSurface, AgentsMain } from "../AgentsSection";
import { AppBanners } from "../AppBanners";
import { ChatsHeader, ChatsHomeSurface, ChatsMain } from "../ChatsSectionParts";
import { HomePage } from "../HomePage";
import { IQMain } from "../IQMain";
import { LiveHeader, LiveHomeSurface, LiveMain } from "../LiveSectionParts";
import { SearchHighlightBanner } from "../SearchHighlightBanner";
import { StepsHeader, StepsMain } from "../steps/StepsSectionParts";
import { TopicsHeader, TopicsHomeSurface, TopicsMain } from "../TopicsSectionParts";
import { WorkflowsHeader, WorkflowsMain } from "../WorkflowsSectionParts";
import { WorkspacesHeader, WorkspacesMain } from "../WorkspacesSectionParts";
import { SearchHighlightProvider } from "../../lib/searchHighlight";
import { TabBar } from "../tabs/TabBar";
import { TabSheetButton } from "../tabs/TabSheet";
import type { NavStyle } from "../../lib/useSidebarNavStyle";
import type { Workspace } from "./useWorkspace";
import type { WorkspaceActions } from "./workspaceActions";

interface Props {
  w: Workspace;
  actions: WorkspaceActions;
}

// The workspace's main pane: one shared header, the banners, and the section
// on screen (or the home launcher).
export function WorkspacePane({ w, actions, navStyle }: Props & { navStyle: NavStyle }) {
  const { atHome, sidebarMode, highlight } = w;
  return (
    <main className="flex-1 flex flex-col min-w-0">
      <TabBar />
      {/* One shared header across every mode: active item title on the left,
          mode-specific actions on the right. */}
      <header className="flex items-center justify-between px-3 md:px-4 h-12 border-b border-border gap-2 md:gap-3">
        {w.narrow && (
          <button
            type="button"
            className="-ml-1 shrink-0 rounded p-2 hover:bg-surface"
            aria-label="Open navigation"
            onClick={() => w.setMobileNavOpen(true)}
          >
            <Menu size={18} />
          </button>
        )}
        <WorkspaceHeaderTitle w={w} actions={actions} />
        {w.narrow && <TabSheetButton />}
      </header>

      {!atHome && sidebarMode === "agents" && <AgentRunErrorBanner controller={w.agents} />}

      <AppBanners />

      <SearchHighlightBanner controller={highlight} atHome={atHome} />

      <div className="flex-1 min-h-0">
        <SearchHighlightProvider term={atHome ? "" : highlight.searchHighlight.trim()}>
          {atHome ? (
            <WorkspaceHome w={w} actions={actions} navStyle={navStyle} />
          ) : (
            <WorkspaceSection w={w} actions={actions} />
          )}
        </SearchHighlightProvider>
      </div>
    </main>
  );
}

function WorkspaceHeaderTitle({ w, actions }: Props) {
  const { sidebarMode, activeSection, topics } = w;
  const openTopic = (tid: number): void => {
    void actions.changeMode("topics");
    void topics.handleSelect(tid);
  };
  if (w.atHome) return <span className="truncate font-medium min-w-0 flex-1">Home</span>;
  if (sidebarMode === "topics") {
    return (
      <TopicsHeader
        controller={topics}
        issueAssociationsEnabled={w.settings?.issue_associations_enabled ?? true}
      />
    );
  }
  if (sidebarMode === "chats") return <ChatsHeader controller={w.chats} />;
  if (sidebarMode === "workspaces") return <WorkspacesHeader controller={w.ws} />;
  if (sidebarMode === "live") {
    return (
      <LiveHeader
        controller={w.live}
        tree={topics.tree}
        globalGithubRepo={(w.settings?.github_repo ?? "").trim()}
        onOpenTopic={openTopic}
      />
    );
  }
  if (activeSection) {
    return (
      <span className="truncate font-medium min-w-0 flex-1">
        {activeSection.Title ? <activeSection.Title host={w.plugins.sectionHost} /> : activeSection.label}
      </span>
    );
  }
  if (sidebarMode === "iq") return <span className="truncate font-medium min-w-0 flex-1">IQ</span>;
  if (sidebarMode === "workflows") return <WorkflowsHeader />;
  if (sidebarMode === "steps") return <StepsHeader controller={w.steps} />;
  return (
    <AgentsHeader
      controller={w.agents}
      tree={topics.tree}
      onOverview={() => void actions.changeMode("agents")}
      onOpenTopic={openTopic}
    />
  );
}

function WorkspaceHome({ w, actions, navStyle }: Props & { navStyle: NavStyle }) {
  const { shell, topics } = w;
  return (
    <HomePage
      liveEnabled={w.liveEnabled}
      showPersona={w.narrow || navStyle === "tabs"}
      pluginSections={shell.enabledSections}
      onNavigate={(mode) => void actions.changeMode(mode).then(() => w.openNavToBrowse(mode))}
      onOpenSettings={() => shell.openSettings()}
      onOpenArchive={shell.openArchive}
      topicSurface={<TopicsHomeSurface controller={topics} />}
      chatSurface={<ChatsHomeSurface controller={w.chats} />}
      liveSurface={<LiveHomeSurface controller={w.live} tree={topics.tree} collections={topics.collections} />}
      agentSurface={
        <AgentsHomeSurface controller={w.agents} onOpenSettings={() => shell.openSettings("agents")} />
      }
    />
  );
}

function WorkspaceSection({ w, actions }: Props) {
  const { sidebarMode, activeSection, topics, reminders, shell } = w;
  const openAgentSettings = (): void => shell.openSettings("agents");
  const openMigration = (): void => shell.openSettings("definitions");
  if (sidebarMode === "topics") {
    return (
      <TopicsMain
        controller={topics}
        onRemindersChanged={reminders.loadReminders}
        onSetRole={actions.setRoleForActive}
      />
    );
  }
  if (sidebarMode === "chats") {
    return (
      <ChatsMain
        controller={w.chats}
        onRemindersChanged={reminders.loadReminders}
        onSetRole={actions.setRoleForActive}
      />
    );
  }
  if (sidebarMode === "workspaces") return <WorkspacesMain controller={w.ws} />;
  if (sidebarMode === "live") {
    return <LiveMain controller={w.live} tree={topics.tree} collections={topics.collections} />;
  }
  if (activeSection) return <activeSection.Main host={w.plugins.sectionHost} />;
  if (sidebarMode === "iq") {
    return (
      <IQMain
        seed={w.iqSeed}
        onOpenResult={(result, query) => void actions.openSearchResult(result, query)}
      />
    );
  }
  if (sidebarMode === "steps") return <StepsMain controller={w.steps} />;
  if (sidebarMode === "workflows") {
    return (
      <WorkflowsMain
        controller={w.workflows}
        onOpenSettings={openAgentSettings}
        onOpenMigration={openMigration}
        onOpenAgent={(id) => void w.agents.openAgent(id)}
      />
    );
  }
  return (
    <AgentsMain
      controller={w.agents}
      onOpenWorkflow={(id) => void w.workflows.openWorkflow(id)}
      onOpenSettings={openAgentSettings}
      onOpenMigration={openMigration}
      onSetRole={actions.setRoleForActive}
    />
  );
}
