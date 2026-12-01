import { AppWindow } from "lucide-react";
import type { PaletteItem } from "../CommandPalette";
import type { TabsStore } from "../../lib/tabsStore";
import { tabMode, tabTitle } from "./tabLabel";

/** "Go to tab" rows in ⌘K for the window's other tabs; none with a single tab. */
export function tabPaletteItems(tabs: TabsStore, onClose: () => void): PaletteItem[] {
  const activeId = tabs.active().id;
  return tabs
    .tabs()
    .filter((tab) => tab.id !== activeId)
    .map((tab) => {
      const title = tabTitle(tab);
      return {
        id: `tab-${tab.id}`,
        label: title,
        hint: "Go to tab",
        keywords: `go to tab switch ${title}`.toLowerCase(),
        icon: AppWindow,
        mode: tabMode(tab) ?? undefined,
        run: () => {
          tabs.activate(tab.id);
          onClose();
        },
      };
    });
}
