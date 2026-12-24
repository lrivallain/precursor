import { useState } from "react";
import { nameProblem } from "./instanceForm";
import { BUTTON, ERROR, FIELD, FIELD_BAD, PRIMARY } from "./ui";

/** The instance's name, edited in place: Enter saves, Escape cancels. */
export function RenameField({
  name,
  taken,
  reset,
  onSave,
  onCancel,
}: {
  name: string;
  taken: string[];
  /** A value always accepted, though the rules would refuse it (`default` for itself). */
  reset?: string;
  /** Resolves to the error to show, or "" once renamed. */
  onSave: (name: string) => Promise<string>;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState(name);
  const [serverError, setServerError] = useState("");
  const [saving, setSaving] = useState(false);
  const value = draft.trim();
  const problem = value === reset ? "" : nameProblem(value, taken, name);
  const error = problem || serverError;

  const save = async () => {
    if (value === name) return onCancel();
    if (problem || saving) return;
    setSaving(true);
    const failure = await onSave(value);
    setSaving(false);
    setServerError(failure);
  };

  return (
    <span className="flex flex-wrap items-center gap-2">
      <input
        autoFocus
        onFocus={(e) => e.currentTarget.select()}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          setServerError("");
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") void save();
          if (e.key === "Escape") onCancel();
        }}
        spellCheck={false}
        aria-label="New name"
        aria-invalid={!!error}
        className={`${FIELD} w-52 text-lg font-semibold ${error ? FIELD_BAD : ""}`}
      />
      <button type="button" className={PRIMARY} disabled={!!problem || saving} onClick={() => void save()}>
        Save
      </button>
      <button type="button" className={BUTTON} onClick={onCancel}>
        Cancel
      </button>
      {error && <span className={ERROR}>{error}</span>}
    </span>
  );
}
