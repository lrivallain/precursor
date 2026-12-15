import { composerDraftStore } from "./composerDraftStore";
import { handOffToPlugins, mayHandOff, type ConversationRef } from "./composerPlugins";

/** Conversations (draft keys) whose draft a plugin is being offered right now. */
const offering = new Set<string>();

/**
 * Give a conversation's draft to a composer plugin active for it (#634).
 * Resolves `true` when the send is over: a plugin took the text, a hand-off
 * of this draft is already running, the pending rewind it must land behind
 * failed, or the conversation was closed meanwhile. `false` lets the normal
 * send run.
 *
 * The draft is cleared only if it still holds what was handed off: a plugin
 * may take a network round trip, and what is typed meanwhile stays.
 */
export async function handOffDraft({
  key,
  text,
  attachments,
  command,
  conversation,
  flush,
  beforeOffer,
}: {
  /** The conversation's draft key (`convKey`). */
  key: string;
  /** The draft as typed. */
  text: string;
  attachments: boolean;
  command: boolean;
  conversation: ConversationRef | null;
  /** Commit a pending rewind first, as a prompt would. */
  flush: () => Promise<boolean>;
  /** Runs once the draft is about to be offered (stop dictation into it). */
  beforeOffer?: () => void;
}): Promise<boolean> {
  const content = text.trim();
  if (!conversation || !mayHandOff(content, { attachments, command })) return false;
  if (offering.has(key)) return true;
  offering.add(key);
  try {
    if (!(await composerDraftStore.sameDraftAfter(key, flush))) return true;
    beforeOffer?.();
    let taken = false;
    const sameDraft = await composerDraftStore.sameDraftAfter(key, async () => {
      taken = await handOffToPlugins(content, conversation);
      return true;
    });
    if (!sameDraft) return true;
    const now = composerDraftStore.draft(key).text;
    const unchanged = now === text;
    if (taken && unchanged) composerDraftStore.takeSent(key, { attachments: false });
    // Typed on after it (or a last dictated words): keep only what was added.
    else if (taken && now.startsWith(text)) composerDraftStore.setText(key, now.slice(text.length).trimStart());
    // Declined but edited meanwhile: the normal send would read the old text.
    return taken || !unchanged;
  } finally {
    offering.delete(key);
  }
}
