import { useId, type FormEvent, type ReactNode } from "react";
import { useEscapeKey } from "../lib/useEscapeKey";
import { BUTTON, PRIMARY } from "./ui";

/**
 * A modal form over the window: Escape or Cancel closes it, except while it
 * is `busy` saving (so its failure still has a form to show in). A click
 * outside does not, so a stray click never throws the user's edits away.
 */
export function Sheet({
  title,
  busy = false,
  onClose,
  onSubmit,
  children,
}: {
  title: string;
  busy?: boolean;
  onClose: () => void;
  onSubmit: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const close = () => {
    if (!busy) onClose();
  };
  useEscapeKey(close);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit();
  };
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4">
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy}
        onSubmit={submit}
        className="grid w-[min(400px,100%)] gap-3 rounded-xl border border-border bg-bg p-5 shadow-2xl"
      >
        <h2 id={titleId} className="text-base font-semibold">
          {title}
        </h2>
        {children}
      </form>
    </div>
  );
}

/** A dialog's Cancel and Save, both off while it saves. */
export function SaveButtons({ saving, onClose }: { saving: boolean; onClose: () => void }) {
  return (
    <div className="flex justify-end gap-2">
      <button type="button" className={BUTTON} disabled={saving} onClick={onClose}>
        Cancel
      </button>
      <button type="submit" className={PRIMARY} disabled={saving}>
        {saving ? "Saving…" : "Save"}
      </button>
    </div>
  );
}
