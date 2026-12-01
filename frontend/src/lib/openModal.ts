/**
 * Whether a dialog matching `selector` is on screen. Hidden tabs stay mounted
 * with their DOM, so a dialog left open in one must not count.
 */
export function isModalOpen(selector = '[aria-modal="true"]'): boolean {
  return [...document.querySelectorAll(selector)].some((el) => el.getClientRects().length > 0);
}
