import { useState } from "react";
import type { Snapshot } from "./bridge";
import { ColorPicker } from "./ColorPicker";
import { InstanceLogo } from "./InstanceLogo";
import { freshColor, nameProblem, portProblem } from "./instanceForm";
import { Sheet } from "./Sheet";
import { BUTTON, ERROR, FIELD, FIELD_BAD, PRIMARY } from "./ui";

const LABEL = "grid gap-1 text-xs text-muted";

/** "Add an instance": name (checked as typed), port, colour. */
export function AddInstanceDialog({
  snapshot,
  onAdd,
  onClose,
}: {
  snapshot: Snapshot;
  /** Resolves to the error to show, or "" once added. */
  onAdd: (name: string, port: number | null, color: string) => Promise<string>;
  onClose: () => void;
}) {
  const taken = snapshot.instances.map((r) => r.name);
  const [name, setName] = useState("");
  const [port, setPort] = useState(snapshot.suggested_port ? String(snapshot.suggested_port) : "");
  const [color, setColor] = useState(() =>
    freshColor(snapshot.named_colors, snapshot.instances.map((r) => r.color)),
  );
  const [serverError, setServerError] = useState("");
  const [saving, setSaving] = useState(false);

  const value = name.trim();
  const problem = value ? nameProblem(value, taken) : "";
  const portError = portProblem(port);
  const blocked = !value || !!problem || !!portError || saving;

  const submit = async () => {
    if (blocked) return;
    setSaving(true);
    const failure = await onAdd(value, port.trim() ? Number(port) : null, color);
    setSaving(false);
    setServerError(failure);
  };

  return (
    <Sheet title="Add an instance" busy={saving} onClose={onClose} onSubmit={() => void submit()}>
      <label className={LABEL}>
        Name
        <input
          autoFocus
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            setServerError("");
          }}
          placeholder="work"
          spellCheck={false}
          aria-invalid={!!problem}
          className={`${FIELD} ${problem ? FIELD_BAD : ""}`}
        />
        {problem && <span className={ERROR}>{problem}</span>}
      </label>
      <label className={LABEL}>
        Port
        <input
          type="number"
          min={1}
          max={65535}
          value={port}
          onChange={(e) => setPort(e.target.value)}
          placeholder="next free one"
          aria-invalid={!!portError}
          className={`${FIELD} ${portError ? FIELD_BAD : ""}`}
        />
        {portError && <span className={ERROR}>{portError}</span>}
      </label>
      <div className={LABEL}>
        Colour
        <ColorPicker value={color} named={snapshot.named_colors} onChange={setColor} />
      </div>
      <div className="flex items-center gap-2">
        <InstanceLogo row={{ name: value || "new", color, is_default: false }} size={28} />
        <span className="text-xs text-muted">Its data goes to its own folder under Precursor’s data directory.</span>
      </div>
      {serverError && <span className={ERROR}>{serverError}</span>}
      <div className="flex justify-end gap-2">
        <button type="button" className={BUTTON} disabled={saving} onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className={PRIMARY} disabled={blocked}>
          {saving ? "Adding…" : "Add"}
        </button>
      </div>
    </Sheet>
  );
}
