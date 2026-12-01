import { useCallback, type KeyboardEvent, type RefObject } from "react";

import { applyMarkdown, type MarkdownAction } from "./markdownFormat";
import { matchesShortcut, type ShortcutId } from "./shortcuts";

export interface UseMarkdownEditor {
  /** Apply a formatting action to the current selection of the textarea. */
  applyFormat: (action: MarkdownAction) => void;
  /**
   * Keyboard handler for the textarea. Returns true when it consumed the event
   * (a formatting shortcut fired) so the caller can skip its own handling.
   */
  handleKeyDown: (e: KeyboardEvent<HTMLTextAreaElement>) => boolean;
}

const FORMAT_SHORTCUTS: [ShortcutId, MarkdownAction][] = [
  ["bold", "bold"],
  ["italic", "italic"],
  ["link", "link"],
  ["code", "code"],
  ["strike", "strikethrough"],
];

/** ⌘/Ctrl + key → formatting action (keys from the shortcut registry). */
function actionForKey(e: KeyboardEvent<HTMLTextAreaElement>): MarkdownAction | null {
  return FORMAT_SHORTCUTS.find(([id]) => matchesShortcut(id, e))?.[1] ?? null;
}

/**
 * Wires a controlled textarea up to the Markdown transforms: `applyFormat` (for
 * toolbar buttons) and `handleKeyDown` (for ⌘/Ctrl shortcuts). Selection is read
 * from — and written back to — the live DOM node so it never fights a stale
 * React value, and the textarea is refocused after each edit.
 */
export function useMarkdownEditor(
  ref: RefObject<HTMLTextAreaElement | null>,
  onValueChange: (value: string) => void,
): UseMarkdownEditor {
  const applyFormat = useCallback(
    (action: MarkdownAction) => {
      const el = ref.current;
      if (!el) return;
      const next = applyMarkdown(action, {
        value: el.value,
        selectionStart: el.selectionStart ?? el.value.length,
        selectionEnd: el.selectionEnd ?? el.value.length,
      });
      onValueChange(next.value);
      // The value prop updates on the next render; restore the caret after it
      // lands so the browser doesn't reset it to the end of the field.
      requestAnimationFrame(() => {
        el.focus();
        el.setSelectionRange(next.selectionStart, next.selectionEnd);
      });
    },
    [ref, onValueChange],
  );

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>): boolean => {
      const action = actionForKey(e);
      if (!action) return false;
      e.preventDefault();
      // Keep the shortcut local — otherwise ⌘K would bubble to the global
      // command-palette toggle instead of inserting a link.
      e.stopPropagation();
      applyFormat(action);
      return true;
    },
    [applyFormat],
  );

  return { applyFormat, handleKeyDown };
}
