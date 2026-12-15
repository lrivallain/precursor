import { useCallback, useEffect, useRef } from "react";
import { isModifierKey, replyPlaceholder, tabReply, type ReplyCycle } from "./replyCycle";

const NONE: readonly string[] = [];

/**
 * The composer's side of the suggested replies: Tab inserts them, cycling
 * until the user takes over (see `replyCycle.ts`).
 */
export function useReplyCycle(
  items: readonly string[] | undefined,
  value: string,
  onChange: (next: string) => void,
) {
  const replies = items ?? NONE;
  const cycleRef = useRef<ReplyCycle | null>(null);
  const key = replies.join("\n");
  useEffect(() => {
    cycleRef.current = null;
  }, [key]);

  /** Handle a key press; true when it was a Tab that moved through the suggestions. */
  const onKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
      if (e.key === "Tab" && !e.ctrlKey && !e.altKey && !e.metaKey) {
        const next = tabReply(replies, value, cycleRef.current, e.shiftKey);
        cycleRef.current = next;
        if (!next) return false;
        e.preventDefault();
        onChange(next.text);
        return true;
      }
      if (!isModifierKey(e.key)) cycleRef.current = null;
      return false;
    },
    [replies, value, onChange],
  );

  /** A click in the text moves the caret: the user took over. */
  const onPointerDown = useCallback(() => {
    cycleRef.current = null;
  }, []);

  const placeholder = value === "" ? replyPlaceholder(replies) : null;
  return { onKeyDown, onPointerDown, placeholder };
}
