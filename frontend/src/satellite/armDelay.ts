// The confirmation's Approve button waits a moment after the window gets
// focus, so a click timed to the window's opening can't land on it.

export const ARM_DELAY_MS = 800;

/**
 * When the wait starts again: on focus, and on any click or key while not yet
 * armed, so a user lured into clicking repeatedly never reaches an armed
 * Approve placed under the cursor. Once armed, it stays armed.
 */
export function restartOn(event: "focus" | "blur" | "input", focusedSince: number | null, now: number): number | null {
  if (event === "blur") return null;
  if (event === "focus") return now;
  return armed(focusedSince, now) ? focusedSince : now;
}

/** Whether Approve may be pressed: focused, and for at least `delayMs`. */
export function armed(focusedSince: number | null, now: number, delayMs = ARM_DELAY_MS): boolean {
  return focusedSince !== null && now - focusedSince >= delayMs;
}
