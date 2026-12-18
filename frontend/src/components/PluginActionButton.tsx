import { useState, type ReactNode } from "react";

/**
 * A plugin's icon button (composer toolbar, message action bar). `run` never
 * rejects (the callers' guarded runners log); it is held until it settles, so
 * a double click doesn't start the same thing twice.
 */
export function PluginActionButton({
  label,
  className,
  run,
  pressed,
  children,
}: {
  label: string;
  className: string;
  /** A toggle's state (`aria-pressed`); omitted for a plain button. */
  pressed?: boolean;
  run: () => Promise<void>;
  children: ReactNode;
}) {
  // aria-disabled rather than disabled: a disabled button drops the keyboard
  // focus that just activated it.
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        if (busy) return;
        setBusy(true);
        void run().finally(() => setBusy(false));
      }}
      aria-disabled={busy || undefined}
      aria-pressed={pressed}
      className={`${className} aria-disabled:opacity-40`}
      aria-label={label}
      data-tooltip={label}
    >
      {children}
    </button>
  );
}
