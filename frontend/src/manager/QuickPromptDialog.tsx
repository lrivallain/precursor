import { useState } from "react";
import { recordShortcut, shortcutLabel } from "../lib/globalShortcut";
import { errorMessage, type QuickPromptInfo } from "./bridge";
import { Sheet } from "./Sheet";
import { BUTTON, ERROR, FIELD, FIELD_BAD, PRIMARY } from "./ui";
import { shortcutStatus } from "./useQuickPromptInfo";

const MAC = /Mac/i.test(navigator.platform);

interface Props {
  info: QuickPromptInfo;
  onSave: (enabled: boolean, shortcut: string) => Promise<void>;
  onClose: () => void;
}

/** The quick prompt's dialog, while it is open and its settings are known. */
export function QuickPromptDialog({ open, info, ...props }: Omit<Props, "info"> & { open: boolean; info: QuickPromptInfo | null }) {
  return open && info ? <QuickPromptForm info={info} {...props} /> : null;
}

/** The quick prompt's global shortcut: on or off, and which keys. */
function QuickPromptForm({ info, onSave, onClose }: Props) {
  const [enabled, setEnabled] = useState(info.enabled);
  const [spec, setSpec] = useState(info.shortcut);
  // Focused and no key pressed yet: the field asks for one.
  const [waiting, setWaiting] = useState(false);
  const [problem, setProblem] = useState("");
  const [saving, setSaving] = useState(false);
  const status = shortcutStatus(info);
  const bad = info.state === "failed" || info.state === "unsupported";

  const submit = async () => {
    setSaving(true);
    try {
      await onSave(enabled, spec);
      onClose();
    } catch (e) {
      setProblem(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet title="Quick prompt" busy={saving} onClose={onClose} onSubmit={() => void submit()}>
      <p className="text-xs text-muted">
        A bar over any app to start a chat or an agent on one of your instances, without opening Precursor first.
      </p>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Open it with a global shortcut
      </label>
      <div className="grid gap-1 text-xs text-muted">
        Shortcut
        <button
          type="button"
          disabled={!enabled}
          onFocus={() => setWaiting(true)}
          onBlur={() => setWaiting(false)}
          onKeyDown={(e) => {
            if (e.key === "Tab" || (e.key === "Escape" && !e.altKey && !e.metaKey && !e.ctrlKey)) return;
            e.preventDefault();
            e.stopPropagation();
            const recorded = recordShortcut(e);
            if (!recorded) return;
            if ("problem" in recorded) {
              setProblem(recorded.problem);
              return;
            }
            setProblem("");
            setWaiting(false);
            setSpec(recorded.spec);
          }}
          aria-invalid={!!problem}
          className={`${FIELD} text-left font-mono disabled:opacity-50 ${problem ? FIELD_BAD : ""}`}
        >
          {waiting ? "Press the keys…" : shortcutLabel(spec, MAC)}
        </button>
        {problem ? (
          <span className={ERROR}>{problem}</span>
        ) : (
          <span>Click the field, then press the keys (a letter, a digit, Space or F1-F12, with Ctrl, Alt or ⌘/Win).</span>
        )}
      </div>
      {status && <p className={bad ? ERROR : "text-xs text-muted"}>{status}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className={BUTTON} disabled={saving} onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className={PRIMARY} disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </button>
      </div>
    </Sheet>
  );
}
