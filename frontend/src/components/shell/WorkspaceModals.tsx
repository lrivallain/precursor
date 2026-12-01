import { AgentSettingsModal } from "../AgentsSection";
import { ChatsSettingsModal } from "../ChatsSectionParts";
import { SidebarReminderModal } from "../RemindersSectionParts";
import { TopicsSettingsModal } from "../TopicsSectionParts";
import { WorkspacesCreateModal } from "../WorkspacesSectionParts";
import type { Workspace } from "./useWorkspace";
import type { WorkspaceActions } from "./workspaceActions";

// The dialogs a workspace's sections open over it.
export function WorkspaceModals({ w, actions }: { w: Workspace; actions: WorkspaceActions }) {
  const { topics, chats, agents, workflows, ws, reminders } = w;
  return (
    <>
      <SidebarReminderModal controller={reminders} />
      <ChatsSettingsModal
        controller={chats}
        collectionId={topics.activeCollectionId}
        onPromoted={async (topic) => {
          void actions.changeMode("topics");
          await topics.openPromotedTopic(topic);
        }}
      />
      <AgentSettingsModal
        controller={agents}
        onOpenWorkflow={(workflowId) => void workflows.openWorkflow(workflowId)}
      />
      <WorkspacesCreateModal controller={ws} />
      <TopicsSettingsModal controller={topics} />
    </>
  );
}
