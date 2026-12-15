import { composerDraftStore } from "./composerDraftStore";
import { handOffToPlugins, mayHandOff, type ConversationRef } from "./composerPlugins";

/**
 * Give a conversation's draft to a composer plugin active for it (#634).
 * Resolves `true` when the send is over: a plugin took the text (the draft is
 * cleared), or the pending rewind it must land behind failed (the draft stays).
 * `false` lets the normal send run.
 */
export async function handOffDraft({
  key,
  text,
  attachments,
  command,
  conversation,
  flush,
}: {
  /** The conversation's draft key (`convKey`). */
  key: string;
  text: string;
  attachments: boolean;
  command: boolean;
  conversation: ConversationRef | null;
  /** Commit a pending rewind first, as a prompt would. */
  flush: () => Promise<boolean>;
}): Promise<boolean> {
  const content = text.trim();
  if (!conversation || !mayHandOff(content, { attachments, command })) return false;
  if (!(await composerDraftStore.sameDraftAfter(key, flush))) return true;
  if (!(await handOffToPlugins(content, conversation))) return false;
  composerDraftStore.takeSent(key, { attachments: false });
  return true;
}
