import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import { ArchivePanel } from "../ArchivePanel";
import { CommandPalette } from "../CommandPalette";
import { DetachedDraftHost } from "../DetachedDraftHost";
import { SettingsPanel } from "../SettingsPanel";
import { ShortcutsHelp } from "../ShortcutsHelp";
import { TooltipProvider } from "../Tooltip";
import { WindowTabBar } from "../tabs/TabBar";
import { TabLeaderHint } from "../tabs/TabLeaderHint";
import { tabCommandItems, tabPaletteItems } from "../tabs/tabPaletteItems";
import { useTabShortcuts } from "../tabs/useTabShortcuts";
import { useTabs, useTabsWindowSync } from "../tabs/useTabs";
import { agentListStore } from "../../lib/agentListStore";
import { useAppNotifications } from "../../lib/appNotifications";
import { loadMcpSignIns } from "../../lib/mcpSignIns";
import { useStoreVersion } from "../../lib/externalStore";
import { subscribeModelPresetSettingsOpen } from "../../lib/modelPresetSettingsOpen";
import { registeredSections, resolveSections, sectionChanges, type SectionPlugin } from "../../lib/plugins";
import { paletteActions } from "../../lib/paletteActions";
import { usePluginDescriptors } from "../../lib/pluginStore";
import { rolesStore } from "../../lib/rolesStore";
import { useSettings } from "../../lib/settingsStore";
import { skillsStore } from "../../lib/skillsStore";
import { getTabsStore } from "../../lib/tabsStore";
import { useGlobalShortcuts } from "../../lib/useGlobalShortcuts";
import { usePluginShortcuts } from "../../lib/usePluginShortcuts";
import { useInstanceFavicon } from "../../lib/useInstanceIdentity";
import { useReadSync } from "../../lib/useReadSync";
import { RouteSourceProvider } from "../../lib/useRoute";
import { useWorkspaceEvents } from "../../lib/useWorkspaceEvents";
import { workspaceRegistry, type ArchiveHandlers } from "../../lib/workspaceRegistry";
import { PluginOverlays } from "./PluginOverlays";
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
 * single stream-completion callback), desktop notifications, global
 * shortcuts, the command palette, the settings and archive panels, and the
 * app-level window events. Its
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
  // "Go to tab…" (`t t`, ⌘K) opens the palette on the tabs alone.
  const [tabsOnly, setTabsOnly] = useState(false);
  // Whatever closes the palette (Esc, ⌘K, ⌘⇧K, a pick), it reopens on everything.
  useEffect(() => {
    if (!paletteOpen) setTabsOnly(false);
  }, [paletteOpen]);
  const openTabPicker = useCallback(() => {
    setTabsOnly(true);
    setPaletteOpen(true);
  }, []);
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
  // Re-resolved when a plugin renames its section (`updateSection`), so every
  // workspace reading it through `useShell()` follows, mounted tabs included.
  const registered = useSyncExternalStore(sectionChanges.subscribe, registeredSections);
  const enabledSections = useMemo(
    () => resolveSections(pluginDescriptors, registered),
    [pluginDescriptors, registered],
  );
  useInstanceFavicon();
  useEffect(() => {
    void skillsStore.load();
    void rolesStore.load();
  }, []);
  useReadSync();
  useWorkspaceEvents();
  useAppNotifications();
  // Which MCP servers share a sign-in, before a sign-in prompt needs it.
  useEffect(() => void loadMcpSignIns(), []);
  useTabsWindowSync(settings?.tabs_max_mounted);
  useTabShortcuts(openTabPicker);
  // After core's listeners, so core always wins a key.
  usePluginShortcuts(enabledSections);

  const services = useMemo<ShellServices>(
    () => ({
      openPalette: () => setPaletteOpen(true),
      openSettings,
      openArchive: () => setArchiveOpen(true),
      openShortcuts: () => setShortcutsOpen(true),
      pluginDescriptors,
      enabledSections,
    }),
    [openSettings, pluginDescriptors, enabledSections],
  );

  return (
    <ShellContext.Provider value={services}>
      {/* App-wide UI acts on the route of the active tab. */}
      <RouteSourceProvider source={getTabsStore().activeSource}>
      <div className="flex h-full w-full flex-col bg-bg text-text">
        <TooltipProvider />
        <DetachedDraftHost />
        {paletteOpen && (
          <ShellPalette
            key={tabsOnly ? "tabs" : "all"}
            tabsOnly={tabsOnly}
            onPickTab={openTabPicker}
            onClose={() => setPaletteOpen(false)}
            onOpenShortcuts={() => setShortcutsOpen(true)}
            liveEnabled={settings?.live_enabled ?? true}
            pluginSections={enabledSections}
          />
        )}
        <TabLeaderHint />
        {shortcutsOpen && <ShortcutsHelp sections={enabledSections} onClose={() => setShortcutsOpen(false)} />}
        {/* Above everything with a single pane: each tab has its own sidebar too. */}
        <WindowTabBar />
        <div className="flex min-h-0 w-full flex-1">{children}</div>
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
        <PluginOverlays sections={enabledSections} />
      </div>
      </RouteSourceProvider>
    </ShellContext.Provider>
  );
}

// The command palette, acting on the active workspace. Mounted only while
// open, so the agent roster is read only then.
function ShellPalette({
  tabsOnly,
  onPickTab,
  onClose,
  onOpenShortcuts,
  liveEnabled,
  pluginSections,
}: {
  tabsOnly: boolean;
  onPickTab: () => void;
  onClose: () => void;
  onOpenShortcuts: () => void;
  liveEnabled: boolean;
  pluginSections: SectionPlugin[];
}) {
  useStoreVersion(agentListStore);
  const tabs = useTabs();
  return (
    <CommandPalette
      onClose={onClose}
      onNavigate={paletteActions.navigate}
      onGoHome={paletteActions.goHome}
      onOpenShortcuts={onOpenShortcuts}
      onOpenResult={paletteActions.openResult}
      onOpenResultInTab={paletteActions.openResultInTab}
      agents={agentListStore.list() ?? []}
      onOpenAgent={(id) => {
        paletteActions.openAgent(id);
        onClose();
      }}
      onNewStepPlan={() => {
        paletteActions.newStepPlan();
        onClose();
      }}
      liveEnabled={liveEnabled}
      pluginSections={pluginSections}
      tabItems={tabPaletteItems(tabs, onClose)}
      tabCommands={tabCommandItems(tabs, onClose, onPickTab)}
      tabsOnly={tabsOnly}
      initialQuery={tabsOnly ? "" : paletteActions.initialQuery()}
    />
  );
}
