import { useState } from "react";
import { Select } from "../components/Select";
import type { UpdateSettingsInfo } from "./bridge";
import { SaveButtons, Sheet } from "./Sheet";
import { ERROR } from "./ui";
import { useSheetSave } from "./useSheetSave";

const CHANNELS = [
  { value: "stable", label: "Releases" },
  { value: "nightly", label: "Nightly" },
] as const;

interface Props {
  info: UpdateSettingsInfo;
  onSave: (next: UpdateSettingsInfo) => Promise<void>;
  onClose: () => void;
}

/** The update settings' dialog, while it is open and its settings are known. */
export function UpdatesDialog({ open, info, ...props }: Omit<Props, "info"> & { open: boolean; info: UpdateSettingsInfo | null }) {
  return open && info ? <UpdatesForm info={info} {...props} /> : null;
}

/** The channel the tray follows, and whether it checks and notifies: one choice for every instance. */
function UpdatesForm({ info, onSave, onClose }: Props) {
  const [draft, setDraft] = useState(info);
  const { saving, problem, submit } = useSheetSave(() => onSave(draft), onClose);

  return (
    <Sheet title="Updates" busy={saving} onClose={onClose} onSubmit={() => void submit()}>
      <p className="text-xs text-muted">
        One install serves every instance and an update replaces it for all of them, so these apply to every instance.
        Updates are never installed on their own: you take them from the tray menu.
      </p>
      <div className="grid gap-1 text-xs text-muted">
        Channel
        <Select
          value={draft.channel}
          onChange={(value) => setDraft({ ...draft, channel: value as UpdateSettingsInfo["channel"] })}
          ariaLabel="Update channel"
          fullWidth
          options={CHANNELS}
        />
        <span>Releases are the tagged versions. Nightly is rebuilt from every change to main: newest features, least tested.</span>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={draft.checks_enabled}
          onChange={(e) => setDraft({ ...draft, checks_enabled: e.target.checked })}
        />
        Check for updates every half hour
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={draft.checks_enabled && draft.notifications_enabled}
          disabled={!draft.checks_enabled}
          onChange={(e) => setDraft({ ...draft, notifications_enabled: e.target.checked })}
        />
        Notify me when an update is available
      </label>
      {problem && <p className={ERROR}>{problem}</p>}
      <SaveButtons saving={saving} onClose={onClose} />
    </Sheet>
  );
}
