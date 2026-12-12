import { useEffect, useRef, useState } from "react";
import { TooltipProvider } from "../components/Tooltip";
import { AddInstanceDialog } from "./AddInstanceDialog";
import { errorMessage, type BridgeListener, type ManagerBridge, type Snapshot } from "./bridge";
import { InstanceDetail } from "./InstanceDetail";
import { QuickPromptDialog } from "./QuickPromptDialog";
import { RemoveInstanceDialog } from "./RemoveInstanceDialog";
import { liveSheet, quickPromptOpen, removeTarget, type SheetState } from "./sheetState";
import { Sidebar } from "./Sidebar";
import { UpdatesDialog } from "./UpdatesDialog";
import { useManager } from "./useManager";
import { useQuickPromptInfo } from "./useQuickPromptInfo";
import { useManagerUpdates } from "./useManagerUpdates";
import { ICON } from "./ui";

/**
 * The Manager window: waits for pywebview's bridge, or says where to open it
 * (until a late bridge comes after all). `connect` subscribes to the bridge.
 */
export function ManagerApp({ connect }: { connect: (onBridge: BridgeListener) => () => void }) {
  const [ready, setReady] = useState<ManagerBridge | null | undefined>(undefined);
  useEffect(() => connect(setReady), [connect]);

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

type Action = (bridge: ManagerBridge) => Promise<Snapshot | null>;

function Manager({ bridge }: { bridge: ManagerBridge }) {
  const manager = useManager(bridge);
  const quick = useQuickPromptInfo(bridge);
  const { snapshot, selected, error, notice } = manager;
  const updates = useManagerUpdates(bridge, manager.showError);
  const [opened, setSheet] = useState<SheetState>(null);
  // The Remove dialog closes when its instance goes (removed elsewhere).
  const sheet = liveSheet(opened, snapshot?.instances ?? null);
  if (sheet !== opened) setSheet(sheet);
  const removing = removeTarget(sheet, snapshot?.instances ?? []);
  const current = useRef(sheet);
  useEffect(() => {
    current.current = sheet;
  });

  /**
   * Runs a dialog's action and closes it on success. Resolves to the error
   * for the dialog; if it has closed meanwhile, the banner shows it instead.
   */
  const fromSheet = async (from: SheetState, name: string, action: Action, done: string, selectAfter?: string) => {
    try {
      await manager.call(name, action, selectAfter);
    } catch (e) {
      const message = errorMessage(e);
      if (current.current !== from) manager.showError(message);
      return message;
    }
    manager.notify(done);
    setSheet((s) => (s === from ? null : s));
    return "";
  };

  const add = (name: string, port: number | null, color: string) =>
    fromSheet(sheet, name, (b) => b.add(name, port, color), `Added “${name}”`, name);

  const remove = (deleteData: boolean) => {
    if (!removing) return Promise.resolve("");
    const name = removing.name;
    const done = deleteData ? `Removed “${name}” and its data` : `Removed “${name}”`;
    return fromSheet(sheet, name, (b) => b.remove(name, deleteData), done);
  };

  return (
    <div className="grid h-screen grid-cols-[220px_1fr] overflow-hidden">
      <Sidebar
        manager={manager}
        quickPrompt={quick.info}
        updates={updates.info}
        onAdd={() => setSheet({ kind: "add" })}
        onQuickPrompt={() => setSheet({ kind: "quick" })}
        onUpdates={() => {
          updates.refresh();
          setSheet({ kind: "updates" });
        }}
      />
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
          <InstanceDetail row={selected} manager={manager} onRemove={() => setSheet({ kind: "remove", name: selected.name })} />
        ) : (
          <div className="grid flex-1 place-items-center text-sm text-muted">{snapshot ? "No instance." : "Loading…"}</div>
        )}
      </div>
      {sheet?.kind === "add" && snapshot && (
        <AddInstanceDialog snapshot={snapshot} onAdd={add} onClose={() => setSheet(null)} />
      )}
      <QuickPromptDialog
        open={quickPromptOpen(sheet)}
        info={quick.info}
        onSave={quick.save}
        onClose={() => setSheet(null)}
      />
      <UpdatesDialog
        open={sheet?.kind === "updates"}
        info={updates.info}
        onSave={updates.save}
        onClose={() => setSheet(null)}
      />
      {removing && (
        <RemoveInstanceDialog row={removing} onRemove={remove} onClose={() => setSheet(null)} />
      )}
      {notice && (
        <div role="status" className="pointer-events-none fixed bottom-5 left-1/2 -translate-x-1/2 rounded-lg bg-gray-900 px-3.5 py-2 text-sm text-white shadow-lg">
          {notice}
        </div>
      )}
    </div>
  );
}
