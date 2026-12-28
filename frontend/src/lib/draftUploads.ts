import { splitSupportedAttachmentFiles, unsupportedAttachmentMessage } from "./attachments";
import type { ComposerDraftStore } from "./composerDraftStore";
import { isShrinkable, shrinkImage } from "./imageDownscale";
import type { Attachment } from "./types";

export interface DraftUploadDeps {
  /** Upload one file into the conversation (topic vs chat). */
  upload: (file: File) => Promise<Attachment>;
  /** Delete an upload nothing can send any more. */
  remove: (id: number) => Promise<unknown>;
}

/**
 * Upload files into the shared draft of `key`: every copy sees the uploads in
 * progress, then the attachments. An upload that lands after the last copy
 * left (even if the conversation was opened again since) is deleted, since
 * nothing can send it.
 */
export async function uploadDraftFiles(
  store: ComposerDraftStore,
  key: string,
  files: Iterable<File>,
  { upload, remove }: DraftUploadDeps,
): Promise<void> {
  const { supported, unsupported } = splitSupportedAttachmentFiles(files);
  if (unsupported.length > 0) store.setError(key, unsupportedAttachmentMessage(unsupported));
  if (supported.length === 0) return;
  if (unsupported.length === 0) store.setError(key, null);
  // Each upload is bound to the draft it started in: if the last copy closes
  // and the conversation reopens meanwhile, its result is deleted, not added
  // to the fresh draft, and its count and errors leave that draft alone.
  const uploads = supported.map(() => store.startUpload(key));
  for (const [i, file] of supported.entries()) {
    try {
      // Only a large image waits on the canvas: anything else starts uploading at once.
      const att = await upload(isShrinkable(file) ? await shrinkImage(file) : file);
      if (!uploads[i].add(att)) void remove(att.id).catch(() => {});
    } catch (err) {
      uploads[i].fail((err as Error).message || "Upload failed");
    } finally {
      uploads[i].settle();
    }
  }
}

/** Drop an attachment from every copy and delete it server-side. */
export async function removeDraftAttachment(
  store: ComposerDraftStore,
  key: string,
  id: number,
  remove: DraftUploadDeps["remove"],
): Promise<void> {
  store.removeAttachment(key, id);
  try {
    await remove(id);
  } catch {
    // Already gone server-side, or bound to a sent message: nothing to do.
  }
}

/** Delete the uploads a released draft left unsent. */
export function deleteOrphans(orphans: readonly Attachment[], remove: DraftUploadDeps["remove"]): void {
  for (const a of orphans) void remove(a.id).catch(() => {});
}
