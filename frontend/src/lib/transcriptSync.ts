import type { ContainerApi } from "./api";

// A transcript changed by this window (a clear, an edit, a deleted reply, a
// rewind, a compaction), told to the other copies of the conversation open
// side by side. The event bus drops this window's own echoes, so without this
// a second pane on the same conversation would keep showing the old messages.

type Listener = (key: string, origin: string | null) => void;

const listeners = new Set<Listener>();

/** Tell every mounted copy of conversation `key` (`convKey`) that its transcript changed; `origin` is the tab that did it. */
export function transcriptChanged(key: string, origin: string | null): void {
  for (const fn of [...listeners]) fn(key, origin);
}

/** Listen for local transcript changes; returns the unsubscribe. */
export function onTranscriptChanged(fn: Listener): () => void {
  listeners.add(fn);
  return () => void listeners.delete(fn);
}

/**
 * Run `refetch` when another copy (not tab `self`) changed conversation `key`.
 * Returns the unsubscribe. The copy refetches its messages in place: its
 * panel isn't remounted, so its draft, attachments and pending undo stay.
 */
export function onSiblingChange(key: string, self: string | null, refetch: () => void): () => void {
  return onTranscriptChanged((changed, origin) => {
    if (changed === key && (origin == null || origin !== self)) refetch();
  });
}

/** `api` whose transcript mutations, once they succeed, notify the other copies of `key`. */
export function withTranscriptSync(api: ContainerApi, key: string, origin: string | null): ContainerApi {
  const after =
    <A extends unknown[], R>(fn: (...args: A) => Promise<R>) =>
    async (...args: A): Promise<R> => {
      const result = await fn(...args);
      transcriptChanged(key, origin);
      return result;
    };
  return {
    ...api,
    deleteMessage: after(api.deleteMessage),
    editMessage: after(api.editMessage),
    clearMessages: after(api.clearMessages),
    rewind: after(api.rewind),
    compact: after(api.compact),
  };
}
