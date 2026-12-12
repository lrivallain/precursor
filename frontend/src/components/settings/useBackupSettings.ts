import { useState } from "react";
import { api } from "../../lib/api";
import type { BackupRunResult } from "../../lib/types";
import type { SettingsSection } from "./settingsSection";
import type { LoadedSettings } from "./useSettingsForm";

/** Backup tab: folder backup preferences and a manual "run now". */
export function useBackupSettings({ adopt }: Pick<LoadedSettings, "adopt">) {
  const [enabled, setEnabled] = useState(false);
  const [dir, setDir] = useState("");
  const [retention, setRetention] = useState(7);
  const [canvases, setCanvases] = useState(true);
  const [localWorkspaces, setLocalWorkspaces] = useState(true);
  const [maxFileMb, setMaxFileMb] = useState(50);
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<BackupRunResult | null>(null);

  const prefs = () => ({
    backup_enabled: enabled,
    backup_dir: dir,
    backup_retention: retention,
    backup_canvases: canvases,
    backup_local_workspaces: localWorkspaces,
    backup_max_file_mb: maxFileMb,
  });

  // Persist the current backup prefs, then run one immediately so the button
  // acts on exactly what the user sees (not a stale saved value). Refreshes the
  // settings snapshot afterwards so the last-run status updates in place.
  async function runNow(): Promise<void> {
    setRunning(true);
    setRunResult(null);
    try {
      adopt(await api.settings.update(prefs()));
      setRunResult(await api.settings.runBackupNow());
      adopt(await api.settings.get());
    } catch (e) {
      setRunResult({
        ok: false,
        status: "error",
        detail: e instanceof Error ? e.message : String(e),
        db_snapshot: null,
        blobs_copied: 0,
        blobs_total: 0,
        definitions_archive: null,
        canvas_archive: null,
        workspace_archives: [],
      });
    } finally {
      setRunning(false);
    }
  }

  const section: SettingsSection = {
    hydrate: (s) => {
      setEnabled(s.backup_enabled);
      setDir(s.backup_dir);
      setRetention(s.backup_retention);
      setCanvases(s.backup_canvases);
      setLocalWorkspaces(s.backup_local_workspaces);
      setMaxFileMb(s.backup_max_file_mb);
    },
    payload: prefs,
    snapshot: [enabled, dir, retention, canvases, localWorkspaces, maxFileMb],
  };
  return {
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
    running,
    runResult,
    runNow,
    section,
  };
}

export type BackupSettings = ReturnType<typeof useBackupSettings>;
