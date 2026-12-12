import { describeUpdates } from "./updateSettings";
import type { UpdateSettingsState } from "./useUpdateSettings";

export function UpdatesTab({ s }: { s: UpdateSettingsState }) {
  const { prefs } = s;
  if (!prefs) return null;
  return (
    <div className="space-y-4">
      <p className="text-[11px] text-muted">
        One install serves every instance, and an update replaces it for all of
        them, so these are set once in <strong>Precursor Manager</strong>: open
        it from the tray menu (Manage instances…) or run{" "}
        <code>precursor manager</code>. Updates are never installed on their
        own: you take them from the tray menu.
      </p>
      <ul className="space-y-1 text-sm">
        {describeUpdates(prefs).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}
