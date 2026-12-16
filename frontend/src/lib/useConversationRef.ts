import { useMemo } from "react";
import type { ConversationRef } from "./composerPlugins";

/** The conversation as an object that stays the same while it does, so a plugin can depend on it in an effect. */
export function useConversationRef({ kind, id, publicId }: ConversationRef): ConversationRef {
  return useMemo<ConversationRef>(() => ({ kind, id, publicId }), [kind, id, publicId]);
}
