import { useState } from "react";
import { Layers, Plus, X } from "lucide-react";
import { Z_INDEX } from "../../lib/constants";
import { STATUS_DOT, tabTitle } from "./tabLabel";
import { useTabs } from "./useTabs";
import { useTabStatuses } from "./useTabStatuses";

/**
 * Phones have no tab bar: the header shows the tab count, which opens a sheet
 * listing the tabs, by pane when there are several (phones show the focused
 * pane only). Nothing shows with a single tab.
 */
export function TabSheetButton() {
  const tabs = useTabs();
  const [open, setOpen] = useState(false);
  const count = tabs.panes().reduce((n, pane) => n + pane.tabs.length, 0);
  if (count < 2) return null;
  return (
    <>
      <button
        type="button"
        className="relative shrink-0 rounded p-2 hover:bg-surface"
        aria-label={`${count} tabs`}
        data-tooltip="Tabs"
        onClick={() => setOpen(true)}
      >
        <Layers size={18} />
        <span className="absolute -top-0.5 -right-0.5 min-w-4 rounded-full bg-accent px-1 text-[10px] leading-4 text-white">
          {count}
        </span>
      </button>
      {open && <TabSheet onClose={() => setOpen(false)} />}
    </>
  );
}

function TabSheet({ onClose }: { onClose: () => void }) {
  const tabs = useTabs();
  const statuses = useTabStatuses();
  const activeId = tabs.active().id;
  const pick = (id: string) => {
    tabs.activate(id);
    onClose();
  };
  return (
    <div className={`fixed inset-0 flex items-end bg-black/40 ${Z_INDEX.MODAL}`} onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Tabs"
        className="w-full max-h-[70vh] overflow-y-auto rounded-t-xl bg-bg border-t border-border p-2"
        onClick={(e) => e.stopPropagation()}
      >
        {tabs.panes().map((pane, i, panes) => (
          <div key={pane.id}>
            {panes.length > 1 && (
              <div className="px-3 pt-2 pb-1 text-[11px] font-medium uppercase tracking-wide text-muted">
                Pane {i + 1}
                {pane.id === tabs.focused().id ? " · on screen" : ""}
              </div>
            )}
            <ul className="flex flex-col">
              {pane.tabs.map((tab) => {
                const status = statuses.get(tab.id);
                const dot = status ? STATUS_DOT[status] : null;
                return (
                  <li key={tab.id} className={`flex items-center rounded ${tab.id === activeId ? "bg-surface" : ""}`}>
                    <button type="button" className="flex flex-1 items-center gap-2 px-3 py-2.5 text-left text-sm min-w-0" onClick={() => pick(tab.id)}>
                      <span className="truncate">{tabTitle(tab)}</span>
                      {dot && <span className={`h-2 w-2 shrink-0 rounded-full ${dot.className}`} aria-label={dot.label} />}
                    </button>
                    <button type="button" className="p-2.5 text-muted" aria-label={`Close ${tabTitle(tab)}`} onClick={() => tabs.close(tab.id)}>
                      <X size={16} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
        <button
          type="button"
          className="mt-1 flex w-full items-center gap-2 rounded px-3 py-2.5 text-sm text-muted hover:bg-surface"
          onClick={() => pick(tabs.openHome())}
        >
          <Plus size={16} /> New tab
        </button>
      </div>
    </div>
  );
}
