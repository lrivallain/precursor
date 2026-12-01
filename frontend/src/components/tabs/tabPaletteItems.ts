import { AppWindow, Plus, RotateCcw, X } from "lucide-react";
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

/**
 * The tab commands in ⌘K, reachable from inside a text field too (where the
 * `t` sequence is not). "Go to tab…" reopens the palette on the tabs alone.
 */
export function tabCommandItems(tabs: TabsStore, onClose: () => void, onPickTab: () => void): PaletteItem[] {
  const command = (id: string, label: string, hint: string, keywords: string, icon: PaletteItem["icon"], act: () => void): PaletteItem => ({
    id: `tab-command-${id}`,
    label,
    hint,
    keywords: `tab ${keywords}`,
    icon,
    run: () => {
      onClose();
      act();
    },
  });
  const several = tabs.tabs().length > 1;
  return [
    command("new", "New tab", "t n", "new open", Plus, () => void tabs.openHome()),
    command("close", "Close tab", "t w", "close", X, () => tabs.close()),
    ...(tabs.state().closed.length > 0
      ? [command("reopen", "Reopen closed tab", "t u", "reopen restore undo closed", RotateCcw, () => tabs.reopenClosed())]
      : []),
    ...(several ? [command("pick", "Go to tab…", "t t", "go to switch pick", AppWindow, onPickTab)] : []),
  ];
}
