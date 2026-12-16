import { useMemo } from "react";
import { replyBadges, type ReplyBadges } from "./messageAuthors";
import { useMessageKinds } from "./messageKinds";
import type { Message } from "./types";

/** `replyBadges` of a transcript, again when a plugin registers its kinds. */
export function useReplyBadges(messages: readonly Message[]): ReplyBadges {
  const kinds = useMessageKinds();
  // `kinds` is the registry's version: a kind registered later changes the result.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useMemo(() => replyBadges(messages), [messages, kinds]);
}
