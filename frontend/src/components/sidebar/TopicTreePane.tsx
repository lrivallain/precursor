import { useMemo, useState } from "react";
import { Pin, Search } from "lucide-react";
import { topicUrl } from "../../lib/routes";
import type { RemindersController } from "../../lib/useRemindersController";
import { useScrollActiveIntoView } from "../../lib/useScrollActiveIntoView";
import type { TopicsController } from "../../lib/useTopicsController";
import { SectionHeader } from "../CollapsibleSection";
import { CollectionSwitcher } from "../CollectionSwitcher";
import { PinnedItem, TopicItem, type TopicRowActions, type TopicRowState } from "./TopicRows";
import { collectPinned, filterTree, useCollapsedTopics } from "./topicTreeView";

interface Props {
  topics: TopicsController;
  reminders: RemindersController;
  streamingTopicIds: number[];
  onManageCollections: () => void;
  collapsedSections: ReadonlySet<string>;
  toggleSection: (key: string) => void;
}

/** The Topics section's body: collections, search, the pinned list and the tree. */
export function TopicTreePane({ topics, reminders, streamingTopicIds, onManageCollections, collapsedSections, toggleSection }: Props) {
  // The topic tree is scoped to the active collection.
  const { collectionTree: tree, collections, activeCollectionId, unreadByCollection } = topics;
  const activeId = topics.activeTopic?.id ?? null;
  const [query, setQuery] = useState("");
  const { collapsedIds, toggleCollapsed } = useCollapsedTopics();
  // Scroll the active topic into view when it's reached from the URL, the
  // command palette or a search — the ref is attached to the active row.
  const activeItemRef = useScrollActiveIntoView<HTMLDivElement>(activeId);

  const filtered = useMemo(() => filterTree(tree, query.trim().toLowerCase()), [tree, query]);
  // Pinned topics surface as a flat list at the top of the sidebar so they
  // are always one click away regardless of where they sit in the tree.
  const pinned = useMemo(() => collectPinned(filtered), [filtered]);

  const actions: TopicRowActions = {
    onSelect: topics.handleSelect,
    onRename: topics.handleRenameTopic,
    onSetRead: topics.handleTopicReadState,
    onTogglePin: topics.handleTopicPin,
    onArchive: topics.handleArchiveTopic,
    onOpenReminder: (id) => reminders.setSidebarReminder({ container: "topic", id }),
    onOpenNotes: (id) => void topics.handleOpenTopicNotes(id),
    collections,
    onMoveToCollection: topics.moveTopicToCollection,
    urlOf: (node) => topicUrl(tree, node, collections),
  };
  const state: TopicRowState = { activeId, activeItemRef, streamingTopicIds, reminderTopicIds: reminders.reminderTopicIds };

  return (
    <>
      <CollectionSwitcher
        collections={collections}
        activeId={activeCollectionId}
        unreadByCollection={unreadByCollection}
        onSelect={topics.chooseCollection}
        onCreate={topics.createCollection}
        onManage={onManageCollections}
      />
      <div className="px-3 py-2 border-b border-border">
        <div className="relative">
          <Search size={14} className="absolute left-2 top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="search"
            placeholder="Search topics..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full pl-7 pr-2 py-1.5 text-sm bg-surface border border-border rounded outline-none focus:border-accent"
          />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {pinned.length > 0 && (
          <div className="mb-2">
            <SectionHeader
              icon={<Pin size={11} />}
              label="Pinned"
              collapsed={collapsedSections.has("pinned")}
              onToggle={() => toggleSection("pinned")}
            />
            {!collapsedSections.has("pinned") && (
              <ul className="space-y-0.5">
                {pinned.map((node) => (
                  <PinnedItem key={`pinned-${node.id}`} node={node} state={state} actions={actions} />
                ))}
              </ul>
            )}
            <div className="mt-2 border-t border-border" />
          </div>
        )}
        {filtered.length === 0 ? (
          <div className="text-sm text-muted px-2 py-4">No topics yet.</div>
        ) : (
          <ul className="space-y-0.5">
            {filtered.map((node) => (
              <TopicItem
                key={node.id}
                node={node}
                depth={0}
                state={state}
                actions={actions}
                collapsedIds={collapsedIds}
                onToggleCollapsed={toggleCollapsed}
                onCreate={topics.handleCreate}
              />
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
