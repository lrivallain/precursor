import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ArchivePanel } from "../ArchivePanel";
import { CommandPalette } from "../CommandPalette";
import { DetachedDraftHost } from "../DetachedDraftHost";
import { SettingsPanel } from "../SettingsPanel";
import { ShortcutsHelp } from "../ShortcutsHelp";
import { TooltipProvider } from "../Tooltip";
import { agentListStore } from "../../lib/agentListStore";
import { useStoreVersion } from "../../lib/externalStore";
import { subscribeModelPresetSettingsOpen } from "../../lib/modelPresetSettingsOpen";
import { resolveSections, type SectionPlugin } from "../../lib/plugins";
import { usePluginDescriptors } from "../../lib/pluginStore";
import { rolesStore } from "../../lib/rolesStore";
import { useSettings } from "../../lib/settingsStore";
import { skillsStore } from "../../lib/skillsStore";
import { useGlobalShortcuts } from "../../lib/useGlobalShortcuts";
import { useReadSync } from "../../lib/useReadSync";
import { useWorkspaceEvents } from "../../lib/useWorkspaceEvents";
import { workspaceRegistry, type ArchiveHandlers } from "../../lib/workspaceRegistry";
import { ShellContext, type ShellServices } from "./shellContext";

const active = workspaceRegistry;

// The archive panel's callbacks, each sent to the active workspace when called.
const archiveHandlers: ArchiveHandlers = {
  onTopicRestored: (topic) => active.dispatch((ws) => ws.archive.onTopicRestored(topic)),
  onTopicDeleted: (id) => active.dispatch((ws) => ws.archive.onTopicDeleted(id)),
  onChatRestored: (chat) => active.dispatch((ws) => ws.archive.onChatRestored(chat)),
  onChatDeleted: (id) => active.dispatch((ws) => ws.archive.onChatDeleted(id)),
  onAgentRestored: (agent) => active.dispatch((ws) => ws.archive.onAgentRestored(agent)),
  onAgentDeleted: (id) => active.dispatch((ws) => ws.archive.onAgentDeleted(id)),
  onSessionRestored: (session) => active.dispatch((ws) => ws.archive.onSessionRestored(session)),
  onSessionDeleted: (id) => active.dispatch((ws) => ws.archive.onSessionDeleted(id)),
  onWorkflowsChanged: () => active.dispatch((ws) => ws.archive.onWorkflowsChanged()),
  onStepPlansChanged: (id) => active.dispatch((ws) => ws.archive.onStepPlansChanged(id)),
};

/**
 * The app-wide half of the app: everything that exists once per window
 * whatever the workspaces show. Settings, plugin descriptors, read sync (the
 * single stream-completion callback), global shortcuts, the command palette,
 * the settings and archive panels, and the app-level window events. Its
 * children are the workspaces; it reaches the active one through
 * `workspaceRegistry`, and they reach it through `ShellContext`.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Core categories plus, via `SectionHost.openSettings`, a plugin page's tab id
  // (`plugin:<id>`, see SettingsPanel), which is why this isn't a closed union.
  const [settingsCategory, setSettingsCategory] = useState<string | undefined>(undefined);
  const openSettings = useCallback((category?: string) => {
    setSettingsCategory(category);
    setSettingsOpen(true);
  }, []);
  useEffect(() => subscribeModelPresetSettingsOpen(() => openSettings("presets")), [openSettings]);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  useGlobalShortcuts({
    setPaletteOpen,
    setShortcutsOpen,
    onAskIQ: (question) => active.dispatch((ws) => ws.askIQ(question)),
    onNew: () => active.dispatch((ws) => ws.newFromShortcut()),
  });

  const settings = useSettings();
  // Sections contributed by installed backend plugins. `null` until the first
  // fetch resolves. Held in a store so toggling a plugin in Settings updates
  // the sidebar, home launcher, palette and router at once.
  const pluginDescriptors = usePluginDescriptors();
  const enabledSections = useMemo(() => resolveSections(pluginDescriptors), [pluginDescriptors]);
  const notificationsEnabledRef = useRef(false);
  useEffect(() => {
    notificationsEnabledRef.current = settings?.notifications_enabled ?? false;
  }, [settings]);
  useEffect(() => {
    void skillsStore.load();
    void rolesStore.load();
  }, []);
  useReadSync();
  useWorkspaceEvents();

  const services = useMemo<ShellServices>(
    () => ({
      openPalette: () => setPaletteOpen(true),
      openSettings,
      openArchive: () => setArchiveOpen(true),
      pluginDescriptors,
      enabledSections,
      notificationsEnabledRef,
    }),
    [openSettings, pluginDescriptors, enabledSections],
  );

  return (
    <ShellContext.Provider value={services}>
      <div className="flex h-full w-full bg-bg text-text">
        <TooltipProvider />
        <DetachedDraftHost />
        {paletteOpen && (
          <ShellPalette
            onClose={() => setPaletteOpen(false)}
            onOpenShortcuts={() => setShortcutsOpen(true)}
            liveEnabled={settings?.live_enabled ?? true}
            pluginSections={enabledSections}
          />
        )}
        {shortcutsOpen && <ShortcutsHelp onClose={() => setShortcutsOpen(false)} />}
        {children}
        {settingsOpen && (
          <SettingsPanel
            initialCategory={settingsCategory}
            onCollectionsChanged={() => active.dispatch((ws) => ws.collectionsChanged())}
            onClose={() => {
              setSettingsOpen(false);
              setSettingsCategory(undefined);
            }}
          />
        )}
        {archiveOpen && <ArchivePanel onClose={() => setArchiveOpen(false)} {...archiveHandlers} />}
      </div>
    </ShellContext.Provider>
  );
}

// The command palette, acting on the active workspace. Mounted only while
// open, so the agent roster is read only then.
function ShellPalette({
  onClose,
  onOpenShortcuts,
  liveEnabled,
  pluginSections,
}: {
  onClose: () => void;
  onOpenShortcuts: () => void;
  liveEnabled: boolean;
  pluginSections: SectionPlugin[];
}) {
  useStoreVersion(agentListStore);
  return (
    <CommandPalette
      onClose={onClose}
      onNavigate={(mode) => void active.dispatch((ws) => ws.changeMode(mode))}
      onGoHome={() => void active.dispatch((ws) => ws.goHome())}
      onOpenShortcuts={onOpenShortcuts}
      onOpenResult={(result, query) => void active.dispatch((ws) => ws.openSearchResult(result, query))}
      agents={agentListStore.list() ?? []}
      onOpenAgent={(id) => {
        active.dispatch((ws) => ws.openAgent(id));
        onClose();
      }}
      onNewStepPlan={() => {
        active.dispatch((ws) => ws.newStepPlan());
        onClose();
      }}
      liveEnabled={liveEnabled}
      pluginSections={pluginSections}
      initialQuery={active.dispatch((ws) => ws.paletteQuery()) ?? ""}
    />
  );
}
