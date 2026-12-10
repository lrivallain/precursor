import { useState } from "react";
import type { InstanceRow } from "./bridge";
import { Sheet } from "./Sheet";
import { BUTTON, DANGER_SOLID, ERROR } from "./ui";

/** "Remove …?": from the registry, and its data folder when asked (and possible). */
export function RemoveInstanceDialog({
  row,
  onRemove,
  onClose,
}: {
  row: InstanceRow;
  /** Resolves to the error to show, or "" once removed. */
  onRemove: (deleteData: boolean) => Promise<string>;
  onClose: () => void;
}) {
  const [deleteData, setDeleteData] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (saving) return;
    setSaving(true);
    const failure = await onRemove(deleteData && row.deletable_data);
    setSaving(false);
    setError(failure);
  };

  return (
    <Sheet title={`Remove “${row.name}”?`} busy={saving} onClose={onClose} onSubmit={() => void submit()}>
      <p className="text-sm">
        It leaves the registry and the tray{row.login_item ? ", and its login item is removed" : ""}.
      </p>
      {row.deletable_data ? (
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            checked={deleteData}
            onChange={(e) => setDeleteData(e.target.checked)}
          />
          <span>
            Also delete its data folder
            <br />
            <span className="break-all font-mono text-xs text-muted">{row.data_dir}</span>
            <br />
            <span className="text-xs text-muted">Conversations, files and settings. This can’t be undone.</span>
          </span>
        </label>
      ) : (
        <p className="text-xs text-muted">
          Its data stays in <span className="break-all font-mono">{row.data_dir}</span>.
        </p>
      )}
      {error && <span className={ERROR}>{error}</span>}
      <div className="flex justify-end gap-2">
        <button type="button" autoFocus className={BUTTON} disabled={saving} onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className={DANGER_SOLID} disabled={saving}>
          {saving ? "Removing…" : deleteData ? "Remove and delete data" : "Remove"}
        </button>
      </div>
    </Sheet>
  );
}
