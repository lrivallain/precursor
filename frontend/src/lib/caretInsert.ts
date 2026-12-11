// Insert text at the caret of a controlled text area: Alt+Enter's newline in
// the composer and the quick prompt.

/** `value` with `text` in place of the `start`–`end` selection. */
export function spliceText(value: string, start: number, end: number, text: string): string {
  return value.slice(0, start) + text + value.slice(end);
}

/** Insert `text` at the caret (over the selection), then put the caret after it. */
export function insertAtCaret(ta: HTMLTextAreaElement, text: string, onChange: (value: string) => void): void {
  const start = ta.selectionStart;
  onChange(spliceText(ta.value, start, ta.selectionEnd, text));
  // After React has written the new value, which moves the caret to the end.
  requestAnimationFrame(() => {
    ta.selectionStart = ta.selectionEnd = start + text.length;
  });
}
