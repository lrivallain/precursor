import { AppWindow, Columns2, PanelLeft, PanelRight, Plus, RotateCcw, X } from "lucide-react";
import type { PaletteItem } from "../CommandPalette";
import type { TabsStore } from "../../lib/tabsStore";
import { moveItems } from "./TabBar";
import { tabMode, tabTitle } from "./tabLabel";

/** "Go to tab" rows in ⌘K for the window's other tabs, in every pane; none with a single tab. */
export function tabPaletteItems(tabs: TabsStore, onClose: () => void): PaletteItem[] {
  const activeId = tabs.active().id;
  const panes = tabs.panes();
  return panes
    .flatMap((pane, i) => pane.tabs.map((tab) => ({ tab, where: panes.length > 1 ? ` (pane ${i + 1})` : "" })))
    .filter(({ tab }) => tab.id !== activeId)
    .map(({ tab, where }) => {
      const title = tabTitle(tab);
      return {
        id: `tab-${tab.id}`,
        label: title,
        hint: `Go to tab${where}`,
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

const MOVE_HINTS: Record<string, string> = { "Move to left pane": "t ⇧←", "Move to right pane": "t ⇧→" };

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
  const panes = tabs.panes().length;
  const several = tabs.tabs().length > 1 || panes > 1;
  const at = tabs.panes().indexOf(tabs.focused());
  return [
    command("new", "New tab", "t n", "new open", Plus, () => void tabs.openHome()),
    command("close", "Close tab", "t w", "close", X, () => tabs.close()),
    ...(tabs.state().closed.length > 0
      ? [command("reopen", "Reopen closed tab", "t u", "reopen restore undo closed", RotateCcw, () => tabs.reopenClosed())]
      : []),
    ...(several ? [command("pick", "Go to tab…", "t t", "go to switch pick", AppWindow, onPickTab)] : []),
    ...(tabs.canSplit() || at < panes - 1
      ? [command("split", "Open tab to the side", "t s", "split side pane right vertical", Columns2, () => void tabs.split())]
      : []),
    ...moveItems(tabs.active()).map((item, i) =>
      command(`move-${i}`, item.label, MOVE_HINTS[item.label] ?? "", "tab move pane side", item.icon, () => void item.onSelect?.()),
    ),
    ...(at > 0 ? [command("left", "Focus pane on the left", "t ←", "pane focus left split", PanelLeft, () => tabs.focusNeighbour(-1))] : []),
    ...(at < panes - 1
      ? [command("right", "Focus pane on the right", "t →", "pane focus right split", PanelRight, () => tabs.focusNeighbour(1))]
      : []),
  ];
}
