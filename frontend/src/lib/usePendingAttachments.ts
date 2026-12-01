import { useEffect, useRef } from "react";
import { api } from "./api";
import { composerDraftStore, useComposerDraft } from "./composerDraftStore";
import { deleteOrphans, removeDraftAttachment, uploadDraftFiles } from "./draftUploads";
import type { Attachment } from "./types";

export interface UsePendingAttachmentsOptions {
  /** The owning conversation (`kind:id`); its copies share the attachments. */
  draftKey: string;
  /** Upload a single file and return the created attachment (topic vs chat). */
  upload: (file: File) => Promise<Attachment>;
}

export interface PendingAttachments {
  pendingAttachments: Attachment[];
  /** Hand the attachments to a send; clears them in every copy. */
  takePendingAttachments: () => Attachment[];
  uploadingCount: number;
  attachmentError: string | null;
  uploadFiles: (files: Iterable<File>) => Promise<void>;
  removeAttachment: (id: number) => Promise<void>;
}

const removeUpload = (id: number) => api.attachments.remove(id);

/**
 * Images/documents uploaded but not yet bound to a sent message, shared by the
 * copies of one conversation (panes side by side) through `composerDraftStore`.
 * They live as orphan rows server-side until `/messages/stream` binds them, or
 * the user removes them, or the last copy leaves the conversation: then they
 * are deleted so they don't accumulate.
 */
export function usePendingAttachments({
  draftKey,
  upload,
}: UsePendingAttachmentsOptions): PendingAttachments {
  const draft = useComposerDraft(draftKey);
  const uploadRef = useRef(upload);
  uploadRef.current = upload;

  useEffect(() => {
    const release = composerDraftStore.retain(draftKey);
    return () => deleteOrphans(release(), removeUpload);
  }, [draftKey]);

  return {
    pendingAttachments: draft.attachments,
    takePendingAttachments: () => composerDraftStore.takeAttachments(draftKey),
    uploadingCount: draft.uploading,
    attachmentError: draft.error,
    uploadFiles: (files) =>
      uploadDraftFiles(composerDraftStore, draftKey, files, {
        upload: (file) => uploadRef.current(file),
        remove: removeUpload,
      }),
    removeAttachment: (id) => removeDraftAttachment(composerDraftStore, draftKey, id, removeUpload),
  };
}
