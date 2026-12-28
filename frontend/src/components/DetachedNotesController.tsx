import { useEffect, useRef, useState } from "react";
import { NotesPanel, type NotesAction } from "./NotesPanel";
import { DetachedWindowPortal } from "./DetachedWindowPortal";
import { api } from "../lib/api";
import { convKey, streamStore } from "../lib/streamStore";
import {
  splitSupportedAttachmentFiles,
  unsupportedAttachmentMessage,
} from "../lib/attachments";
import { shrinkImage } from "../lib/imageDownscale";
import type { DetachedSession } from "../lib/detachedDraftStore";
import { notifyNoteDraftChanged } from "../lib/detachedDraftStore";
import { subscribeDetachedNotesAppend, type NoteAppendRequest } from "../lib/notesOpen";
import type { NoteDraftAttachment } from "../lib/types";

interface Props {
  session: DetachedSession;
  /** Remove the session from the store (which closes the window). */
  onDone: () => void;
}

/** The popped-out container's notes endpoints, plus the topic-only issue comment. */
function notesApi(session: DetachedSession) {
  const id = session.containerId;
  return {
    ...api.container(session.container, id).notes,
    postComment:
      session.container === "topic"
        ? (t: string, ids: number[]) => api.github.postUpdate(id, t, ids)
        : undefined,
  };
}

/**
 * Standalone notes scratch pad that lives in its own browser window and keeps
 * acting on the conversation it was popped out from — even after the user
 * navigates elsewhere in the main app. State lives here (in the persistent
 * app-level host), while the view is rendered into the detached window.
 */
export function DetachedNotesController({ session, onDone }: Props) {
  const backend = notesApi(session);
  const streamKey = convKey(session.container, session.containerId);

  const announceDraftChanged = () =>
    notifyNoteDraftChanged(session.container, session.containerId);

  const [attachments, setAttachments] = useState<NoteDraftAttachment[]>(
    session.initialAttachments ?? [],
  );
  const [uploadingAttachments, setUploadingAttachments] = useState(0);
  const [attachmentsError, setAttachmentsError] = useState<string | null>(null);
  const [rephrasing, setRephrasing] = useState(false);
  const [rephrasedText, setRephrasedText] = useState<string | undefined>(undefined);
  const [acting, setActing] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [appendRequest, setAppendRequest] = useState<NoteAppendRequest | undefined>(undefined);

  useEffect(
    () =>
      subscribeDetachedNotesAppend(session.container, session.containerId, (text) =>
        setAppendRequest({ text, nonce: Date.now() }),
      ),
    [session.container, session.containerId],
  );

  // The view owns the live text; mirror it here so a raw window close can still
  // persist the draft.
  const latestText = useRef(session.initialText);
  const attachmentsRef = useRef(attachments);
  attachmentsRef.current = attachments;

  async function rephrase(text: string): Promise<void> {
    if (!text.trim()) return;
    setRephrasing(true);
    setError(null);
    try {
      const res = await backend.rephrase(text);
      setRephrasedText(res.text);
      setRephrasing(false);
    } catch (err) {
      setRephrasing(false);
      setError((err as Error).message);
    }
  }

  async function uploadFiles(files: Iterable<File>): Promise<void> {
    const { supported, unsupported } = splitSupportedAttachmentFiles(files);
    if (supported.length === 0) {
      if (unsupported.length > 0) setAttachmentsError(unsupportedAttachmentMessage(unsupported));
      return;
    }
    setAttachmentsError(unsupported.length > 0 ? unsupportedAttachmentMessage(unsupported) : null);
    setUploadingAttachments((n) => n + supported.length);
    try {
      for (const file of supported) {
        try {
          const att = await backend.uploadAttachment(await shrinkImage(file));
          setAttachments((prev) => [...prev, att]);
        } catch (err) {
          setAttachmentsError((err as Error).message || "Upload failed");
        }
      }
    } finally {
      setUploadingAttachments((n) => Math.max(0, n - supported.length));
    }
  }

  async function removeAttachment(id: number): Promise<void> {
    setAttachments((prev) => prev.filter((a) => a.id !== id));
    try {
      await backend.deleteAttachment(id);
    } catch {
      /* ignore stale ids */
    }
  }

  async function saveDraft(text: string): Promise<void> {
    const trimmed = text.trim();
    if (!trimmed && attachmentsRef.current.length === 0) return;
    setSavingDraft(true);
    setError(null);
    try {
      await backend.saveDraft(trimmed);
      announceDraftChanged();
      onDone();
    } catch (err) {
      setSavingDraft(false);
      setError((err as Error).message);
    }
  }

  async function runAction(action: NotesAction, text: string): Promise<void> {
    const trimmed = text.trim();
    const attachmentIds = attachmentsRef.current.map((a) => a.id);
    if (!trimmed && attachmentIds.length === 0) return;
    setActing(true);
    setError(null);
    try {
      if (action === "append") {
        await backend.append(trimmed, attachmentIds);
        await backend.clearDraft().catch(() => {});
        announceDraftChanged();
        onDone();
      } else if (action === "append-and-ask") {
        const body = trimmed ? `**Notes**\n\n${trimmed}` : "**Notes**";
        void streamStore.start(streamKey, body, undefined, undefined, attachmentIds);
        onDone();
      } else if (action === "post-comment" && backend.postComment) {
        await backend.postComment(trimmed, attachmentIds);
        await backend.clearDraft().catch(() => {});
        announceDraftChanged();
        onDone();
      }
    } catch (err) {
      setActing(false);
      setError((err as Error).message);
    }
  }

  // The panel's X (close) button — persist whatever is there, then tear down.
  function cancel(text: string): void {
    latestText.current = text;
    void persistAndClose();
  }

  // Raw OS window close — persist the last-known text best-effort.
  async function persistAndClose(): Promise<void> {
    const trimmed = latestText.current.trim();
    if (trimmed || attachmentsRef.current.length > 0) {
      await backend.saveDraft(trimmed).catch(() => {});
      announceDraftChanged();
    }
    onDone();
  }

  return (
    <DetachedWindowPortal
      title={session.title}
      onUserClose={() => void persistAndClose()}
    >
      <NotesPanel
        variant="embedded"
        hasIssue={session.hasIssue ?? false}
        allowPostComment={session.allowPostComment ?? false}
        initialText={session.initialText}
        loadingDraft={false}
        savingDraft={savingDraft}
        rephrasing={rephrasing}
        acting={acting}
        error={error}
        attachments={attachments}
        uploadingAttachments={uploadingAttachments}
        attachmentsError={attachmentsError}
        rephrasedText={rephrasedText}
        appendRequest={appendRequest}
        onTextChange={(t) => {
          latestText.current = t;
        }}
        onRephrase={rephrase}
        onSaveDraft={saveDraft}
        onAction={runAction}
        onAttachFiles={uploadFiles}
        onRemoveAttachment={removeAttachment}
        onCancel={cancel}
      />
    </DetachedWindowPortal>
  );
}
