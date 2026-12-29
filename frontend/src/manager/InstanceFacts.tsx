import type { ReactNode } from "react";
import type { InstanceRow } from "./bridge";
import { ColorPicker } from "./ColorPicker";
import { logoColor } from "./instanceState";
import type { Manager } from "./useManager";

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <span className="text-muted">{label}</span>
      <span className="min-w-0">{children}</span>
    </>
  );
}

const MONO = "break-all font-mono text-xs";

/** A satellite's gateway: its address serves that gateway's UI here (ADR-0003). */
function GatewayFact({ row }: { row: InstanceRow }) {
  const state = !row.running ? "satellite, stopped" : row.gateway_connected ? "connected" : "not connected";
  return (
    <Fact label="Satellite of">
      {row.gateway ? <span className={MONO}>{row.gateway}</span> : <span className="text-muted">not paired yet</span>}
      <span className="ml-2 text-xs text-muted">{state}</span>
    </Fact>
  );
}

/** Address, version, folders, start at login and colour. */
export function InstanceFacts({ row, manager }: { row: InstanceRow; manager: Manager }) {
  const { run, snapshot } = manager;
  const name = row.name;
  const busy = manager.isBusy(name);
  return (
    <div className="grid grid-cols-[120px_1fr] items-center gap-x-3 gap-y-2 text-[13px]">
      {row.role === "satellite" && <GatewayFact row={row} />}
      <Fact label="Address">
        {row.url ? (
          <span className={MONO}>{row.url}</span>
        ) : (
          <span className="text-muted">Port {row.port}, when running</span>
        )}
      </Fact>
      <Fact label="Version">{row.version || "—"}</Fact>
      <Fact label="Data">
        <span className={MONO}>{row.data_dir}</span>
      </Fact>
      <Fact label="Start at login">
        <LoginSwitch
          on={row.login_item}
          disabled={busy}
          onToggle={(enabled) =>
            void run(name, (b) => b.set_login_item(name, enabled), enabled ? "Starts at login" : "No longer starts at login")
          }
        />
      </Fact>
      <Fact label="Colour">
        <ColorPicker
          // An uncoloured instance shows the colour derived from its name
          // (`default`: none, it keeps the Precursor logo).
          value={row.color || (logoColor(row) ?? "")}
          named={snapshot?.named_colors ?? {}}
          disabled={busy}
          onChange={(color) => void run(name, (b) => b.set_color(name, color))}
          onClear={row.color ? () => void run(name, (b) => b.set_color(name, "")) : undefined}
          clearHint={row.is_default ? "Back to the Precursor logo" : undefined}
        />
      </Fact>
    </div>
  );
}

function LoginSwitch({
  on,
  disabled,
  onToggle,
}: {
  on: boolean;
  disabled: boolean;
  onToggle: (enabled: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label="Start at login"
      disabled={disabled}
      onClick={() => onToggle(!on)}
      className="inline-flex items-center gap-2 disabled:opacity-50"
    >
      <span className={`relative inline-block h-[18px] w-[30px] rounded-full transition-colors ${on ? "bg-green-500" : "bg-gray-300 dark:bg-gray-600"}`}>
        <span
          className={`absolute top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow transition-all ${on ? "left-[14px]" : "left-0.5"}`}
        />
      </span>
      <span>{on ? "On" : "Off"}</span>
    </button>
  );
}
