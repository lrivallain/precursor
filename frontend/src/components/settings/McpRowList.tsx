import type { ReactNode } from "react";
import { X } from "lucide-react";
import { removeAt, replaceAt, type HeaderRow } from "./mcpServerForm";

export const ROW_INPUT = "flex-1 bg-surface border border-border rounded px-2 py-1 text-xs font-mono outline-none focus:border-accent";

export function RowList({
  label,
  addLabel,
  onAdd,
  note,
  children,
}: {
  label: string;
  addLabel: string;
  onAdd: () => void;
  /** Shown between the heading and the rows. */
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <label className="block text-xs text-muted">{label}</label>
        <button type="button" onClick={onAdd} className="text-[10px] text-accent hover:underline">
          {addLabel}
        </button>
      </div>
      {note}
      <div className="space-y-1">{children}</div>
    </div>
  );
}

export function RemoveRow({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="p-1 rounded hover:bg-surface text-muted hover:text-red-500"
      aria-label={label}
      data-tooltip="Remove"
    >
      <X size={12} />
    </button>
  );
}

/** Editable name/value rows (HTTP headers, extra authorization parameters). */
export function KeyValueRows({
  label,
  addLabel,
  rows,
  onChange,
  keyPlaceholder,
  removeLabel,
  note,
}: {
  label: string;
  addLabel: string;
  rows: HeaderRow[];
  onChange: (rows: HeaderRow[]) => void;
  keyPlaceholder: string;
  removeLabel: string;
  note?: ReactNode;
}) {
  return (
    <RowList label={label} addLabel={addLabel} onAdd={() => onChange([...rows, { key: "", value: "" }])} note={note}>
      {rows.map((row, i) => (
        <div key={i} className="flex gap-1">
          <input
            type="text"
            value={row.key}
            onChange={(e) => onChange(replaceAt(rows, i, { ...row, key: e.target.value }))}
            placeholder={keyPlaceholder}
            className={ROW_INPUT}
          />
          <input
            type="text"
            value={row.value}
            onChange={(e) => onChange(replaceAt(rows, i, { ...row, value: e.target.value }))}
            placeholder="value"
            className={ROW_INPUT}
          />
          <RemoveRow label={removeLabel} onClick={() => onChange(removeAt(rows, i))} />
        </div>
      ))}
    </RowList>
  );
}
