import { useMemo, useState, useSyncExternalStore } from "react";
import { registeredSettingsPages, resolveSettingsPages, settingsPageChanges } from "../../lib/plugins";
import { usePluginDescriptors } from "../../lib/pluginStore";
import { CATEGORIES, PLUGIN_TAB_PREFIX, initialSettingsCategory, type Category, type CategoryDef } from "./panelConfig";

/** The active settings tab, and the tab list with plugin pages appended. */
export function useSettingsCategories(initialCategory: Category | undefined) {
  const [category, setCategory] = useState<Category>(() => initialSettingsCategory(initialCategory));
  // Settings pages contributed by installed plugins, appended as their own group.
  // Re-read when a plugin renames its page (`updateSettingsPage`).
  const pluginDescriptors = usePluginDescriptors();
  const registered = useSyncExternalStore(settingsPageChanges.subscribe, registeredSettingsPages);
  const pluginPages = useMemo(
    () => resolveSettingsPages(pluginDescriptors, registered),
    [pluginDescriptors, registered],
  );
  const allCategories = useMemo<ReadonlyArray<CategoryDef>>(
    () => [
      ...CATEGORIES,
      ...pluginPages.map((page) => ({
        id: `${PLUGIN_TAB_PREFIX}${page.id}`,
        label: page.label,
        icon: page.icon as CategoryDef["icon"],
        group: "Plugins" as const,
      })),
    ],
    [pluginPages],
  );
  const activePluginPage = useMemo(
    () => pluginPages.find((p) => `${PLUGIN_TAB_PREFIX}${p.id}` === category) ?? null,
    [pluginPages, category],
  );
  return { category, setCategory, allCategories, activePluginPage };
}
