// Which conversations a mounted workspace shows, counted per conversation:
// with panes side by side the same chat can be on screen twice, and leaving
// it in one copy must not act as if it were left everywhere (the unused side
// chat discard, useChatsController). Pure module state, no React.

const holds = new Map<string, number>();

/** Count `key` as shown by one more view; returns the release. */
export function holdView(key: string): () => void {
  holds.set(key, (holds.get(key) ?? 0) + 1);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const n = (holds.get(key) ?? 1) - 1;
    if (n > 0) holds.set(key, n);
    else holds.delete(key);
  };
}

/** Whether a view still shows `key`. */
export function isViewHeld(key: string): boolean {
  return (holds.get(key) ?? 0) > 0;
}
