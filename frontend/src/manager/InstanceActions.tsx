import type { InstanceRow } from "./bridge";
import type { Manager } from "./useManager";
import { BUTTON, PRIMARY } from "./ui";

/** The row of buttons under the header: what its state allows, then the files. */
export function InstanceActions({ row, manager }: { row: InstanceRow; manager: Manager }) {
  const { run } = manager;
  const busy = manager.isBusy(row.name);
  const name = row.name;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {row.state === "running" && (
        <>
          <button type="button" className={PRIMARY} disabled={busy} onClick={() => void run(name, (b) => b.open(name))}>
            Open
          </button>
          {row.role === "satellite" && (
            <button
              type="button"
              className={BUTTON}
              disabled={busy}
              data-tooltip="The folders this satellite shares, and its link"
              onClick={() => void run(name, (b) => b.manage_sharing(name))}
            >
              Manage sharing
            </button>
          )}
          <button type="button" className={BUTTON} disabled={busy} onClick={() => void run(name, (b) => b.stop(name))}>
            Stop
          </button>
          <button
            type="button"
            className={BUTTON}
            disabled={busy}
            onClick={() => void run(name, (b) => b.restart(name), `Restarted “${name}”`)}
          >
            Restart
          </button>
        </>
      )}
      {row.state === "error" && row.running && (
        <button type="button" className={BUTTON} disabled={busy} onClick={() => void run(name, (b) => b.stop(name))}>
          Stop
        </button>
      )}
      {row.state === "stopped" && (
        <button type="button" className={PRIMARY} disabled={busy} onClick={() => void run(name, (b) => b.start(name))}>
          {busy ? "Starting…" : "Start"}
        </button>
      )}
      <button
        type="button"
        className={row.state === "error" ? PRIMARY : BUTTON}
        onClick={() => void run(name, (b) => b.edit_env(name))}
        data-tooltip={row.env_file}
      >
        Edit .env
      </button>
      <button
        type="button"
        className={BUTTON}
        onClick={() => void run(name, (b) => b.reveal(name))}
        data-tooltip={row.data_dir}
      >
        Data folder
      </button>
      <button
        type="button"
        className={BUTTON}
        disabled={!row.log_file}
        onClick={() => void run(name, (b) => b.open_log(name))}
        data-tooltip={row.log_file ?? "No log yet"}
      >
        Log file
      </button>
    </div>
  );
}
