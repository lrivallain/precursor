import { useEffect } from "react";
import type { SettingsPagePlugin } from "../../lib/plugins";
import type { PluginDrafts } from "../../lib/pluginDrafts";
import { identityKey } from "../../lib/identityKey";
import { PluginSettingsScope } from "../../lib/pluginSettings";
import { PluginBoundary } from "../PluginBoundary";

interface Props {
  page: SettingsPagePlugin;
  drafts: PluginDrafts;
  onOpenPlugins: () => void;
}

/**
 * A plugin's settings page in the Settings panel. It sits in a `PluginBoundary`
 * (#672), so a page that throws shows a message instead of taking the panel
 * down, Plugins tab included. The key gives a replaced component a fresh try;
 * leaving the tab and coming back does too, since the page unmounts.
 */
export function PluginSettingsPage({ page, drafts, onOpenPlugins }: Props) {
  return (
    <PluginSettingsScope value={{ drafts, label: page.label }}>
      <PluginBoundary
        key={`${page.id}:${identityKey(page.Component)}`}
        what={`plugin settings page "${page.id}"`}
        fallback={<PageFailed pageId={page.id} drafts={drafts} onOpenPlugins={onOpenPlugins} />}
      >
        <page.Component />
      </PluginBoundary>
    </PluginSettingsScope>
  );
}

function PageFailed({ pageId, drafts, onOpenPlugins }: { pageId: string; drafts: PluginDrafts; onOpenPlugins: () => void }) {
  // Its draft (keyed by the page id, the plugin's storage namespace) can no
  // longer be seen or fixed: drop it, so it doesn't keep the panel dirty.
  useEffect(() => drafts.discard(pageId), [drafts, pageId]);
  return (
    <div role="alert" className="rounded border border-red-500/30 bg-red-500/10 p-4 text-sm space-y-2">
      <p className="font-medium text-red-500">This plugin's settings page failed to load.</p>
      <p className="text-muted">
        The browser console has the details. Unsaved changes on this page were discarded. You can turn the
        plugin off under{" "}
        <button type="button" onClick={onOpenPlugins} className="text-accent underline hover:no-underline">
          Plugins
        </button>
        .
      </p>
    </div>
  );
}
