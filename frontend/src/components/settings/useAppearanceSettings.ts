import { useState } from "react";
import { setFont, getStoredFont, type FontChoice } from "../../lib/font";
import { setTheme, getStoredTheme, type Theme } from "../../lib/theme";
import { DEFAULT_MAX_MOUNTED } from "../../lib/tabsStore";
import type { SettingsSection } from "./settingsSection";

/** Appearance tab: theme and font (applied on Save), the quick-actions button and the tabs kept open. */
export function useAppearanceSettings() {
  // Theme and font start from what this browser shows, not the server copy.
  const [theme, setThemeState] = useState<Theme>(getStoredTheme());
  const [font, setFontState] = useState<FontChoice>(getStoredFont());
  const [showQuickActions, setShowQuickActions] = useState(true);
  const [tabsMaxMounted, setTabsMaxMounted] = useState(DEFAULT_MAX_MOUNTED);
  const section: SettingsSection = {
    hydrate: (s) => {
      setShowQuickActions(s.show_quick_actions ?? true);
      setTabsMaxMounted(s.tabs_max_mounted ?? DEFAULT_MAX_MOUNTED);
    },
    payload: () => ({
      theme,
      font_family: font,
      show_quick_actions: showQuickActions,
      tabs_max_mounted: tabsMaxMounted,
    }),
    snapshot: [theme, font, showQuickActions, tabsMaxMounted],
    onSaved: () => {
      setTheme(theme);
      setFont(font);
      return undefined;
    },
  };
  return {
    theme,
    setThemeState,
    font,
    setFontState,
    showQuickActions,
    setShowQuickActions,
    tabsMaxMounted,
    setTabsMaxMounted,
    section,
  };
}

export type AppearanceSettings = ReturnType<typeof useAppearanceSettings>;
