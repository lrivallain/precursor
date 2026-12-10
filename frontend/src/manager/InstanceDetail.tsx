import { useState } from "react";
import { errorMessage, type InstanceRow } from "./bridge";
import { InstanceActions } from "./InstanceActions";
import { InstanceFacts } from "./InstanceFacts";
import { InstanceLogo } from "./InstanceLogo";
import { colourToPin, removeBlocker, renameBlocker, shownState } from "./instanceState";
import { LogTailBox } from "./LogTailBox";
import { RenameField } from "./RenameField";
import { StateBadge } from "./StateBadge";
import { DANGER, ERROR, ICON } from "./ui";
import type { Manager } from "./useManager";

/** The selected instance: header, actions, facts, live log, danger zone. */
export function InstanceDetail({
  row,
  manager,
  onRemove,
}: {
  row: InstanceRow;
  manager: Manager;
  onRemove: () => void;
}) {
  const busy = manager.isBusy(row.name);
  const removeWhy = removeBlocker(row, busy);
  return (
    <main className="grid min-h-0 content-start gap-3.5 overflow-auto px-6 py-5">
      <Header key={row.name} row={row} manager={manager} />
      <InstanceActions row={row} manager={manager} />
      {row.error && <div className={ERROR}>{row.error}</div>}
      <InstanceFacts row={row} manager={manager} />
      <LogTailBox bridge={manager.bridge} name={row.name} paused={busy} />
      <div className="flex items-center gap-2.5 border-t border-border pt-3">
        <span className="flex-1 text-xs text-muted">
          {removeWhy || "Removes it from the registry; its data can go too."}
        </span>
        <button type="button" className={DANGER} disabled={!!removeWhy} onClick={onRemove}>
          Remove instance…
        </button>
      </div>
    </main>
  );
}

function Header({ row, manager }: { row: InstanceRow; manager: Manager }) {
  const [renaming, setRenaming] = useState(false);
  const busy = manager.isBusy(row.name);
  const renameWhy = renameBlocker(row, busy);
  const taken = manager.snapshot?.instances.map((r) => r.name) ?? [];

  const save = async (name: string): Promise<string> => {
    try {
      // The header remounts under the new name (its key), which ends the edit.
      await manager.call(
        row.name,
        async (b) => {
          // Keep the logo it has: an uncoloured one's colour comes from its name.
          const pin = colourToPin(row);
          if (pin) await b.set_color(row.name, pin);
          return b.rename(row.name, name);
        },
        name,
      );
    } catch (e) {
      return errorMessage(e);
    }
    manager.notify(`Renamed to “${name}”`);
    return "";
  };

  return (
    <div className="flex items-center gap-3">
      <InstanceLogo row={row} size={40} />
      {renaming && !renameWhy ? (
        <RenameField name={row.name} taken={taken} onSave={save} onCancel={() => setRenaming(false)} />
      ) : (
        <>
          <h1 className="m-0 truncate text-xl font-semibold">{row.name}</h1>
          <button
            type="button"
            className={ICON}
            disabled={!!renameWhy}
            onClick={() => setRenaming(true)}
            aria-label="Rename"
            data-tooltip={renameWhy || "Rename"}
          >
            ✎
          </button>
        </>
      )}
      <span className="flex-1" />
      <StateBadge state={shownState(row, busy)} />
    </div>
  );
}
