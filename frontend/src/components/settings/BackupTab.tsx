import type { BackupRunResult } from "../../lib/types";
import { BackupFilesSection, BackupStatusSection } from "./BackupSections";
import { NumberInput } from "./NumberInput";

export function BackupTab({
  enabled,
  setEnabled,
  dir,
  setDir,
  retention,
  setRetention,
  canvases,
  setCanvases,
  localWorkspaces,
  setLocalWorkspaces,
  maxFileMb,
  setMaxFileMb,
  lastRunAt,
  lastStatus,
  lastError,
  lastDetail,
  running,
  runResult,
  onRunNow,
}: {
  enabled: boolean;
  setEnabled: (v: boolean) => void;
  dir: string;
  setDir: (v: string) => void;
  retention: number;
  setRetention: (v: number) => void;
  canvases: boolean;
  setCanvases: (v: boolean) => void;
  localWorkspaces: boolean;
  setLocalWorkspaces: (v: boolean) => void;
  maxFileMb: number;
  setMaxFileMb: (v: number) => void;
  lastRunAt: string | null;
  lastStatus: string | null;
  lastError: string | null;
  lastDetail: string | null;
  running: boolean;
  runResult: BackupRunResult | null;
  onRunNow: () => void;
}) {
  return (
    <div className="space-y-6">
      <p className="text-[11px] text-muted">
        Copy the database and attachment files into a folder on a daily schedule.
        Point this at a cloud-synced directory (e.g. OneDrive, Dropbox, iCloud
        Drive) to keep an off-machine copy. The live database stays on local disk —
        only a consistent snapshot is written to the folder, which is safe to sync.
      </p>

      <section className="space-y-3">
        <label className="flex items-start gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
            className="mt-0.5 accent-accent"
          />
          <span>
            <span className="block text-sm">Enable daily backup</span>
            <span className="block text-[11px] text-muted">
              Runs about once every 24 hours while the app is running.
            </span>
          </span>
        </label>

        <div>
          <label className="block text-xs text-muted mb-1">Backup folder</label>
          <input
            type="text"
            value={dir}
            onChange={(e) => setDir(e.target.value)}
            placeholder="/Users/you/OneDrive/precursor-backups"
            className="w-full bg-surface border border-border rounded px-2 py-1.5 text-sm outline-none focus:border-accent"
          />
          <p className="text-[11px] text-muted mt-1">
            Absolute path to an existing, writable directory. Snapshots go under{" "}
            <code className="font-mono">db/</code>, attachment files under{" "}
            <code className="font-mono">blobs/</code> and zipped definitions under{" "}
            <code className="font-mono">definitions/</code>, canvases under{" "}
            <code className="font-mono">canvas/</code> and local workspaces under{" "}
            <code className="font-mono">workspaces/</code>.
          </p>
        </div>

        <div>
          <label className="block text-xs text-muted mb-1">
            Snapshots to keep
          </label>
          <NumberInput
            value={retention}
            min={1}
            max={3650}
            onCommit={setRetention}
          />
          <p className="text-[11px] text-muted mt-1">
            Older dated database snapshots are pruned. Attachment files are kept
            indefinitely (they are de-duplicated, so this is cheap).
          </p>
        </div>
      </section>

      <BackupFilesSection
        canvases={canvases}
        setCanvases={setCanvases}
        localWorkspaces={localWorkspaces}
        setLocalWorkspaces={setLocalWorkspaces}
        maxFileMb={maxFileMb}
        setMaxFileMb={setMaxFileMb}
      />

      <BackupStatusSection
        dir={dir}
        lastRunAt={lastRunAt}
        lastStatus={lastStatus}
        lastError={lastError}
        lastDetail={lastDetail}
        running={running}
        runResult={runResult}
        onRunNow={onRunNow}
      />
    </div>
  );
}
