/**
 * Tab through the model's suggested replies in the composer.
 *
 * In an empty composer, Tab inserts the first suggestion; each further Tab
 * (Shift+Tab goes back) swaps in the next one, as long as the user hasn't
 * taken over: any other key, a click in the text or an edit ends the cycle and
 * Tab goes back to its default.
 */

/** The suggestion Tab last put in the draft. */
export interface ReplyCycle {
  index: number;
  text: string;
}

/** Where Tab takes the draft, or null when Tab keeps its default behaviour. */
export function tabReply(
  items: readonly string[],
  value: string,
  cycle: ReplyCycle | null,
  back: boolean,
): ReplyCycle | null {
  if (items.length === 0) return null;
  if (cycle && value === cycle.text && items[cycle.index] === cycle.text) {
    const index = (cycle.index + (back ? -1 : 1) + items.length) % items.length;
    return { index, text: items[index] };
  }
  // Shift+Tab in an empty composer still moves the focus backwards.
  if (value !== "" || back) return null;
  return { index: 0, text: items[0] };
}

/** The placeholder announcing the first suggestion, or null when there is none. */
export function replyPlaceholder(items: readonly string[]): string | null {
  if (items.length === 0) return null;
  const more = items.length > 1 ? `, again for the next (${items.length})` : "";
  return `${items[0]}  ·  Tab to use it${more}`;
}

/** The keys that alone don't mean the user took over (held with Tab or a click). */
export function isModifierKey(key: string): boolean {
  return key === "Shift" || key === "Control" || key === "Alt" || key === "Meta";
}
