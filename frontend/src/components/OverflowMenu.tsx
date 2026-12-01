import { useEffect, useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import type { LucideIcon } from "lucide-react";

export interface MenuItem {
  label: string;
  icon?: LucideIcon;
  onSelect: () => void | Promise<void>;
  disabledReason?: string;
  danger?: boolean;
  /** Draws a divider above the item. */
  separated?: boolean;
}

/**
 * The "⋯" menu that keeps secondary actions out of sight, so each screen shows
 * one obvious next action. Items that can't run stay listed with their reason.
 */
export function OverflowMenu({
  items,
  label = "More actions",
  align = "right",
  buttonClassName = "inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border text-muted transition hover:bg-surface hover:text-fg",
  iconSize = 16,
  onOpen,
}: {
  items: MenuItem[];
  label?: string;
  align?: "left" | "right";
  /** Classes of the "⋯" trigger, to match the toolbar it sits in. */
  buttonClassName?: string;
  iconSize?: number;
  /** Called as the menu opens, e.g. to clear a notice it would cover. */
  onOpen?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (items.length === 0) return null;
  return (
    <div className="relative shrink-0" ref={ref}>
      <button
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        data-tooltip={label}
        onClick={() => {
          if (!open) onOpen?.();
          setOpen(!open);
        }}
        className={buttonClassName}
      >
        <MoreHorizontal size={iconSize} />
      </button>
      {open && (
        <div
          role="menu"
          aria-label={label}
          className={`absolute z-30 mt-1 min-w-52 rounded-lg border border-border bg-bg py-1 shadow-lg ${
            align === "right" ? "right-0" : "left-0"
          }`}
        >
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <div key={item.label} className={item.separated ? "mt-1 border-t border-border pt-1" : ""}>
                <button
                  type="button"
                  role="menuitem"
                  disabled={item.disabledReason !== undefined}
                  data-tooltip={item.disabledReason}
                  onClick={() => {
                    setOpen(false);
                    void item.onSelect();
                  }}
                  className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-surface disabled:cursor-not-allowed disabled:opacity-50 ${
                    item.danger ? "text-red-600 dark:text-red-300" : "text-fg"
                  }`}
                >
                  {Icon && <Icon size={14} className="shrink-0" aria-hidden />}
                  {item.label}
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

