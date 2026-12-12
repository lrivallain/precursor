// A dialog's Save: busy while it runs, closed on success, the error kept for the form.
import { useState } from "react";
import { errorMessage } from "./bridge";

export function useSheetSave(save: () => Promise<void>, onClose: () => void) {
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");
  const submit = async () => {
    setSaving(true);
    try {
      await save();
      onClose();
    } catch (e) {
      setProblem(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };
  return { saving, problem, setProblem, submit };
}
