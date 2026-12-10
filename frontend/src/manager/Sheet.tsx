import { useId, type FormEvent, type ReactNode } from "react";
import { useEscapeKey } from "../lib/useEscapeKey";

/**
 * A modal form over the window: Escape or a click outside closes it, except
 * while it is `busy` saving (so its failure still has a form to show in).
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
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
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
