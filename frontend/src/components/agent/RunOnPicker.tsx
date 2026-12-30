import { useId } from "react";
import { Laptop } from "lucide-react";

import {
  GATEWAY_VALUE,
  runOnError,
  runOnLabel,
  runOnOf,
  runOnOptions,
  type HostFields,
  type RunOn,
} from "../../lib/runOn";
import { useRunOnChoices } from "../../lib/useRunOnChoices";
import { Select } from "../Select";

interface Props {
  value: RunOn;
  onChange: (value: RunOn) => void;
  disabled?: boolean;
  /** What no satellite means here: "This gateway", or a step's "Where its agent runs". */
  gatewayLabel?: string;
}

/** "Run on": this gateway, or a satellite and a folder there its policy opens to agents (#703). */
export function RunOnPicker({ value, onChange, disabled, gatewayLabel }: Props) {
  const listId = useId();
  const { satellites, folders, foldersError } = useRunOnChoices(value.satellite);
  const error = runOnError(value, folders);
  const pick = (name: string) => {
    if (!name) return onChange({ satellite: null, folder: null });
    onChange({
      satellite: name,
      folder: name === value.satellite ? value.folder : null,
    });
  };
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-2 text-[12px]">
        <Laptop size={13} className="shrink-0 text-muted" />
        <span className="shrink-0 font-medium">Run on</span>
        <Select
          value={value.satellite ?? GATEWAY_VALUE}
          onChange={pick}
          options={runOnOptions(satellites, value.satellite, gatewayLabel)}
          disabled={disabled}
          ariaLabel="Run on"
          size="sm"
        />
      </div>
      {value.satellite && (
        <div className="space-y-1 pl-[21px]">
          <input
            type="text"
            list={listId}
            value={value.folder ?? ""}
            disabled={disabled}
            placeholder={folders?.[0] ?? "/Users/me/projects/x"}
            aria-label="Folder on the satellite"
            onChange={(e) =>
              onChange({
                satellite: value.satellite,
                folder: e.target.value || null,
              })
            }
            className="w-full rounded border border-border bg-bg px-2 py-1 font-mono text-[11px] outline-none focus:border-accent"
          />
          <datalist id={listId}>
            {(folders ?? []).map((f) => (
              <option key={f} value={f} />
            ))}
          </datalist>
          <p className="text-[11px] leading-relaxed text-muted">
            {foldersError
              ? `Its folders couldn't be listed: ${foldersError}`
              : folders && folders.length === 0
                ? "This satellite lets agents run in none of its folders: turn Agents on for one in This satellite, on the laptop."
                : "Its shell, files and tools are the laptop's, in this folder; approvals stay here."}
          </p>
          {error && <p className="text-[11px] text-red-500">{error}</p>}
        </div>
      )}
    </div>
  );
}

/** "on mac · /Users/me/x" beside an agent's title; nothing when it runs on the gateway. */
export function RunOnChip({ host }: { host: HostFields }) {
  const label = runOnLabel(runOnOf(host));
  if (!label) return null;
  return (
    <span
      className="inline-flex min-w-0 shrink items-center gap-1 rounded-full border border-border bg-surface px-2 py-0.5 text-[11px] text-muted"
      data-tooltip="Runs on this satellite, in this folder: its shell and files are that machine's"
    >
      <Laptop size={12} className="shrink-0" />
      <span className="max-w-[16rem] truncate">{label}</span>
    </span>
  );
}
