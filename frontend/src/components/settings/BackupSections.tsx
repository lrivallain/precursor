import type { BackupRunResult } from "../../lib/types";
import { NumberInput } from "./NumberInput";

/** What the backup zips besides the database: canvases, local workspaces, the size cap. */
export function BackupFilesSection({
  canvases,
  setCanvases,
  localWorkspaces,
  setLocalWorkspaces,
  maxFileMb,
  setMaxFileMb,
}: {
  canvases: boolean;
  setCanvases: (v: boolean) => void;
  localWorkspaces: boolean;
  setLocalWorkspaces: (v: boolean) => void;
  maxFileMb: number;
  setMaxFileMb: (v: number) => void;
}) {
  return (
      <section className="space-y-3">
        <h3 className="text-sm font-medium">Files</h3>
        <label className="flex items-start gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={canvases}
            onChange={(e) => setCanvases(e.target.checked)}
            className="mt-0.5 accent-accent"
          />
          <span>
            <span className="block text-sm">Back up canvases</span>
            <span className="block text-[11px] text-muted">
              Zips the files of every conversation canvas.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={localWorkspaces}
            onChange={(e) => setLocalWorkspaces(e.target.checked)}
            className="mt-0.5 accent-accent"
          />
          <span>
            <span className="block text-sm">Back up local workspaces</span>
            <span className="block text-[11px] text-muted">
              Workspaces Precursor created without git. A folder you attached is
              included only when you tick "Include in backups" on that workspace (everything in it is copied, secrets included, unless a .gitignore excludes it).
              Git workspaces are not backed up here: their remote is the backup, so
              uncommitted or unpushed work isn't covered.
            </span>
          </span>
        </label>
        <div>
          <label className="block text-xs text-muted mb-1">Largest file to back up (MB)</label>
          <NumberInput value={maxFileMb} min={1} max={10240} onCommit={setMaxFileMb} />
          <p className="text-[11px] text-muted mt-1">
            Bigger files are skipped, and so are files a <code className="font-mono">.gitignore</code>{" "}
            excludes. The last run lists what was skipped.
          </p>
        </div>
      </section>
  );
}

/** The last run's outcome and the "Back up now" button. */
export function BackupStatusSection({
  dir,
  lastRunAt,
  lastStatus,
  lastError,
  lastDetail,
  running,
  runResult,
  onRunNow,
}: {
  dir: string;
  lastRunAt: string | null;
  lastStatus: string | null;
  lastError: string | null;
  lastDetail: string | null;
  running: boolean;
  runResult: BackupRunResult | null;
  onRunNow: () => void;
}) {
  const lastRunLabel = lastRunAt ? new Date(lastRunAt).toLocaleString() : "Never";
  return (
      <section className="space-y-3">
        <h3 className="text-sm font-medium">Status</h3>
        <div className="text-[11px] text-muted">
          <div>
            Last run: <span className="text-fg">{lastRunLabel}</span>
            {lastStatus && (
              <span
                className={
                  lastStatus === "ok"
                    ? " text-emerald-600 dark:text-emerald-400"
                    : " text-red-600 dark:text-red-400"
                }
              >
                {" "}
                ({lastStatus})
              </span>
            )}
          </div>
          {lastError && (
            <div className="text-red-600 dark:text-red-400 mt-1">{lastError}</div>
          )}
          {lastDetail && <div className="mt-1">{lastDetail}</div>}
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={onRunNow}
            disabled={running || !dir}
            className="px-3 py-1.5 rounded border border-border text-sm hover:bg-surface disabled:opacity-50"
          >
            {running ? "Backing up..." : "Back up now"}
          </button>
          {!dir && (
            <span className="text-[11px] text-muted">
              Set a backup folder first.
            </span>
          )}
        </div>

        {runResult && (
          <div
            className={
              "text-[11px] rounded border px-3 py-2 " +
              (runResult.ok
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                : "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300")
            }
          >
            {runResult.detail}
          </div>
        )}
      </section>
  );
}
