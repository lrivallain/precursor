import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { lastSeenLabel } from "../lib/mobileAccess";
import {
  remoteApi,
  type RemoteSession,
  type SatellitePairing,
  type SatelliteShares,
} from "../lib/remoteAccessApi";
import { satelliteCommands, satelliteNameProblem } from "../lib/satellites";
import { useBusyAction } from "../lib/useBusyAction";
import { SetupCommands } from "./SetupCommands";

interface Props {
  satellites: RemoteSession[];
  /** The tunnel is up: a new satellite can pair through it. */
  canAdd: boolean;
  busy: boolean;
  onRevoke: (id: string) => void;
}

/**
 * Satellites (ADR-0003): other machines lending this Precursor their tools
 * while they are on. Each shows whether it is connected; signing one out
 * cuts it and removes its tools.
 */
export function MobileAccessSatellites({ satellites, canAdd, busy, onRevoke }: Props) {
  const [adding, setAdding] = useState(false);
  if (satellites.length === 0 && !canAdd) return null;
  return (
    <div className="mb-3">
      <h3 className="text-xs uppercase tracking-wide text-muted mb-1">Satellites</h3>
      {satellites.length === 0 && !adding && (
        <p className="text-xs text-muted mb-2">
          Lend this Precursor the folders and commands of another machine, such as a laptop, whenever
          it is on.
        </p>
      )}
      {satellites.length > 0 && (
        <ul className="text-sm divide-y divide-border mb-2">
          {satellites.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-2 py-1">
              <span
                aria-hidden
                className={`h-2 w-2 shrink-0 rounded-full ${s.online ? "bg-green-500" : "bg-border"}`}
              />
              <span className="flex-1 min-w-0 truncate font-mono text-xs" data-tooltip={`Its tools: ${s.label}__…`}>
                {s.label}
              </span>
              <span className="shrink-0 text-xs text-muted">
                {s.online ? "Connected" : `Offline · ${lastSeenLabel(s.last_used_at)}`}
              </span>
              {s.online && <SharesToggle name={s.label} />}
              <button type="button" className="text-xs underline" disabled={busy} onClick={() => onRevoke(s.id)}>
                Sign out
              </button>
            </li>
          ))}
        </ul>
      )}
      {canAdd && (adding ? <AddSatellite onDone={() => setAdding(false)} /> : <AddButton onClick={() => setAdding(true)} />)}
    </div>
  );
}

/** What a satellite shares, read only, on demand: it is changed on the satellite. */
function SharesToggle({ name }: { name: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="text-xs underline" onClick={() => setOpen((o) => !o)}>
        {open ? "Hide shares" : "Shares"}
      </button>
      {open && <SharesList name={name} />}
    </>
  );
}

function SharesList({ name }: { name: string }) {
  const [shares, setShares] = useState<SatelliteShares | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    remoteApi.satelliteShares(name).then(setShares, (e: unknown) => setFailed(String(e)));
  }, [name]);
  const note = failed ?? shares?.error ?? (shares && !shares.online ? "Offline: it can't say right now." : null);
  return (
    <div className="basis-full pl-4 text-xs">
      {!shares && !failed && <p className="text-muted">Asking {name}…</p>}
      {note && <p className="text-muted">{note}</p>}
      {shares?.online && !shares.error && (
        <>
          {shares.roots.length === 0 && <p className="text-muted">Nothing shared.</p>}
          <ul>
            {shares.roots.map((r) => (
              <li key={r.path} className="flex gap-2">
                <span className="min-w-0 flex-1 break-all font-mono">{r.path}</span>
                <span className="text-muted">
                  {[r.write ? "writing" : null, r.commands ? "commands" : null, r.agents ? "agents" : null]
                    .filter(Boolean)
                    .join(", ") || "read only"}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="text-muted">Change it on {name}: This satellite, in its settings.</p>
    </div>
  );
}

function AddButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border"
      onClick={onClick}
    >
      <Plus size={14} />
      Add a satellite
    </button>
  );
}

function AddSatellite({ onDone }: { onDone: () => void }) {
  const [name, setName] = useState("laptop");
  const [pairing, setPairing] = useState<SatellitePairing | null>(null);
  const { busy, error, run } = useBusyAction();
  const problem = satelliteNameProblem(name);
  if (pairing) {
    const until = new Date(pairing.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return (
      <div className="rounded border border-border p-2">
        <p className="text-xs text-muted mb-2">
          On the satellite&apos;s machine, with Precursor installed, run these in a terminal. The link
          works once, until {until}. The pair command then shows the file where you list the folders
          it shares: none until you add them.
        </p>
        <SetupCommands commands={satelliteCommands(pairing)} />
        <div className="flex justify-end">
          <button type="button" className="text-xs underline" onClick={onDone}>
            Done
          </button>
        </div>
      </div>
    );
  }
  return (
    <form
      className="rounded border border-border p-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!problem) void run(async () => setPairing(await remoteApi.satellitePairing(name)));
      }}
    >
      <label className="flex items-center gap-2 text-sm">
        <span className="shrink-0 text-muted">Name</span>
        <input
          aria-label="Satellite name"
          className="flex-1 min-w-0 rounded border border-border bg-bg px-2 py-1 font-mono text-xs"
          maxLength={32}
          value={name}
          onChange={(e) => setName(e.target.value.trim())}
        />
      </label>
      <p className="mt-1 text-xs text-muted">
        Its tools are named after it: <span className="font-mono">{name || "name"}__read_file</span>.
      </p>
      {problem && <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">{problem}</p>}
      {error && <p className="mt-1 text-xs text-red-500">{error}</p>}
      <div className="mt-2 flex justify-end gap-3">
        <button type="button" className="text-xs underline" onClick={onDone}>
          Cancel
        </button>
        <button
          type="submit"
          className="px-3 py-1 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50"
          disabled={busy || problem !== null}
        >
          Make a pairing link
        </button>
      </div>
    </form>
  );
}
