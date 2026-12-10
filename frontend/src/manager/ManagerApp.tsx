import { useEffect, useState } from "react";
import { TooltipProvider } from "../components/Tooltip";
import { AddInstanceDialog } from "./AddInstanceDialog";
import { errorMessage, type ManagerBridge } from "./bridge";
import { InstanceDetail } from "./InstanceDetail";
import { RemoveInstanceDialog } from "./RemoveInstanceDialog";
import { Sidebar } from "./Sidebar";
import { useManager } from "./useManager";
import { ICON } from "./ui";

/** The Manager window: waits for pywebview's bridge, or says where to open it. */
export function ManagerApp({ bridge }: { bridge: Promise<ManagerBridge | null> }) {
  const [ready, setReady] = useState<ManagerBridge | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    void bridge.then((b) => {
      if (live) setReady(b);
    });
    return () => {
      live = false;
    };
  }, [bridge]);

  return (
    <>
      <TooltipProvider />
      {ready === undefined ? null : ready === null ? <OutsideWindow /> : <Manager bridge={ready} />}
    </>
  );
}

function OutsideWindow() {
  return (
    <div className="grid h-screen place-items-center p-6">
      <div className="grid max-w-md justify-items-center gap-3 text-center">
        <img src="/logo.svg" width={48} height={48} alt="" aria-hidden="true" />
        <h1 className="text-lg font-semibold">Precursor Manager</h1>
        <p className="text-sm text-muted">
          Open this window from the Precursor tray (Manage instances…) or run{" "}
          <code className="rounded bg-surface px-1 font-mono">precursor manager</code>.
        </p>
      </div>
    </div>
  );
}

type Sheet = "add" | "remove" | null;

function Manager({ bridge }: { bridge: ManagerBridge }) {
  const manager = useManager(bridge);
  const [sheet, setSheet] = useState<Sheet>(null);
  const { snapshot, selected, error, notice } = manager;

  const add = async (name: string, port: number | null, color: string): Promise<string> => {
    try {
      await manager.call(name, (b) => b.add(name, port, color), name);
    } catch (e) {
      return errorMessage(e);
    }
    manager.notify(`Added “${name}”`);
    setSheet(null);
    return "";
  };

  const remove = async (deleteData: boolean): Promise<string> => {
    if (!selected) return "";
    const name = selected.name;
    try {
      await manager.call(name, (b) => b.remove(name, deleteData));
    } catch (e) {
      return errorMessage(e);
    }
    manager.notify(deleteData ? `Removed “${name}” and its data` : `Removed “${name}”`);
    setSheet(null);
    return "";
  };

  return (
    <div className="grid h-screen grid-cols-[220px_1fr] overflow-hidden">
      <Sidebar manager={manager} onAdd={() => setSheet("add")} />
      <div className="flex min-h-0 min-w-0 flex-col">
        {error && (
          <div role="alert" className="flex items-start gap-2 border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
            <span className="flex-1 whitespace-pre-wrap">{error}</span>
            <button type="button" className={ICON} onClick={manager.clearError} aria-label="Dismiss" data-tooltip="Dismiss">
              ✕
            </button>
          </div>
        )}
        {selected ? (
          <InstanceDetail row={selected} manager={manager} onRemove={() => setSheet("remove")} />
        ) : (
          <div className="grid flex-1 place-items-center text-sm text-muted">{snapshot ? "No instance." : "Loading…"}</div>
        )}
      </div>
      {sheet === "add" && snapshot && (
        <AddInstanceDialog snapshot={snapshot} onAdd={add} onClose={() => setSheet(null)} />
      )}
      {sheet === "remove" && selected && (
        <RemoveInstanceDialog row={selected} onRemove={remove} onClose={() => setSheet(null)} />
      )}
      {notice && (
        <div role="status" className="pointer-events-none fixed bottom-5 left-1/2 -translate-x-1/2 rounded-lg bg-gray-900 px-3.5 py-2 text-sm text-white shadow-lg">
          {notice}
        </div>
      )}
    </div>
  );
}
