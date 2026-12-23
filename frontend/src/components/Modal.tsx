import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import { Z_INDEX } from "../lib/constants";
import { useDialogFocus } from "../lib/useDialogFocus";
import { useIsActiveTab } from "../lib/tabContext";

export interface ModalProps {
  /** Dismiss handler, invoked on backdrop click and Escape (when enabled). */
  onClose?: () => void;
  children: ReactNode;
  /** Class list for the centered panel (width, background, border, padding). */
  panelClassName?: string;
  /** Inline style for the centered panel (e.g. explicit resizable width/height). */
  panelStyle?: React.CSSProperties;
  /** Backdrop tint utility. Defaults to a translucent black scrim. */
  backdropClassName?: string;
  /** Stacking tier from the shared Z_INDEX scale. Defaults to MODAL. */
  zIndex?: string;
  /** Add padding around the panel so it never touches the viewport edge. */
  padded?: boolean;
  /**
   * Close when the backdrop (outside the panel) is clicked. Default true.
   * Pass false for a dialog the user types into: a stray click outside must
   * not throw their edits away (Cancel, the close button or Escape still do).
   */
  closeOnBackdrop?: boolean;
  /** Close when Escape is pressed. Default false to match legacy modals. */
  closeOnEscape?: boolean;
  role?: "dialog" | "alertdialog";
  /**
   * Move keyboard focus into the panel, keep Tab inside it, and give it back
   * to what had it on close. Default false: most dialogs focus a field themselves.
   */
  manageFocus?: boolean;
  /** Out of reach of focus and pointer, e.g. while a dialog opened from it is on top. */
  inert?: boolean;
  labelledBy?: string;
  describedBy?: string;
}

/**
 * Backdrop + centered panel shell shared by the app's modals. Owns the scrim,
 * outside-click dismissal, and optional Escape handling so individual dialogs
 * only supply their panel content. The click test uses mousedown target
 * identity so dragging a selection out of the panel doesn't dismiss it.
 */
export function Modal({
  onClose,
  children,
  panelClassName,
  panelStyle,
  backdropClassName = "bg-black/40",
  zIndex = Z_INDEX.MODAL,
  padded = false,
  closeOnBackdrop = true,
  closeOnEscape = false,
  role = "dialog",
  manageFocus = false,
  inert = false,
  labelledBy,
  describedBy,
}: ModalProps) {
  // A hidden tab stays mounted: its keys belong to the tab on screen.
  const tabActive = useIsActiveTab();
  const panel = useRef<HTMLDivElement>(null);
  useDialogFocus(panel, manageFocus);
  useEffect(() => {
    if (!tabActive) return;
    if (!closeOnEscape) return;
    function onKeyDown(e: KeyboardEvent): void {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose?.();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeOnEscape, onClose, tabActive]);

  return (
    <div
      className={`fixed inset-0 flex items-center justify-center ${backdropClassName} ${zIndex}${
        padded ? " p-4" : ""
      }`}
      inert={inert}
      onMouseDown={(e) => {
        if (closeOnBackdrop && e.target === e.currentTarget) onClose?.();
      }}
    >
      <div
        ref={panel}
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        className={panelClassName}
        style={panelStyle}
      >
        {children}
      </div>
    </div>
  );
}
