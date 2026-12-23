// Keyboard focus for a dialog: moved in when it opens, kept inside with Tab,
// and given back to what had it (the button that opened it) when it closes.
import { useEffect, type RefObject } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Where Tab (or Shift+Tab) goes among `count` controls from `current` (-1: none of them), wrapping around. */
export function nextFocusIndex(count: number, current: number, backwards: boolean): number {
  if (count === 0) return -1;
  if (current < 0) return backwards ? count - 1 : 0;
  return (current + (backwards ? count - 1 : 1)) % count;
}

export function useDialogFocus(panel: RefObject<HTMLElement | null>, enabled: boolean): void {
  useEffect(() => {
    const root = panel.current;
    if (!enabled || !root) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const controls = () => [...root.querySelectorAll<HTMLElement>(FOCUSABLE)];
    if (!root.contains(document.activeElement)) controls()[0]?.focus();
    function onKeyDown(e: KeyboardEvent): void {
      if (e.key !== "Tab") return;
      const list = controls();
      const next = nextFocusIndex(list.length, list.indexOf(document.activeElement as HTMLElement), e.shiftKey);
      e.preventDefault();
      list[next]?.focus();
    }
    root.addEventListener("keydown", onKeyDown);
    return () => {
      root.removeEventListener("keydown", onKeyDown);
      if (opener?.isConnected) opener.focus();
    };
  }, [enabled, panel]);
}
