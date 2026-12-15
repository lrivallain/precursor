import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import { useConfirm } from "../components/ConfirmDialog";
import { api } from "./api";
import {
  commandsForSurface,
  formatMemoryList,
  nextSyntheticMessageId,
  parseMemoryStoreArg,
  parseMemoryUpdateArg,
} from "./commands";
import { rolesStore } from "./rolesStore";
import { resolveSkillPrompt } from "./skillPrompt";
import {
  containerFields,
  convKey,
  mergeConversation,
  streamStore,
  useStreamView,
  type ConvKind,
} from "./streamStore";
import { failedTurnUserMessageId } from "./systemNotice";
import { useApprovals, type ApprovalsController } from "./useApprovals";
import { useChatScroll, type ChatScroll } from "./useChatScroll";
import type { ComposerInput } from "./useComposerInput";
import { useMessageDeletion, type MessageDeletion } from "./useMessageDeletion";
import { useReplyEdit, type ReplyEditController } from "./useReplyEdit";
import {
  useNotesDraft,
  type NotesDraftController,
  type UseNotesDraftOptions,
} from "./useNotesDraft";
import { composerDraftStore } from "./composerDraftStore";
import { handOffDraft } from "./composerHandOff";
import { usePendingAttachments } from "./usePendingAttachments";
import { useReminders, type RemindersController } from "./useReminders";
import { inCut, useRewind, type RewindController } from "./useRewind";
import { useTurnTimeline, type TurnTimeline } from "./useTurnTimeline";
import { useWindowedMessages } from "./useWindowedMessages";
import { useDiscussionTarget, useMessageJump } from "./useMessageLink";
import type { ComposerAttachments } from "../components/Composer";
import { useTabId } from "./tabContext";
import { onSiblingChange, withTranscriptSync } from "./transcriptSync";
import type { Message, WorkspaceTurnContext } from "./types";
import { offeredSuggestions } from "./suggestions";

/**
 * Erase a conversation's transcript and drop its client-side stream buffer, so a
 * finished turn still buffered (e.g. after a failed post-stream reload) can't
 * reappear. A reply still streaming is stopped first; otherwise its tail would
 * be persisted after the clear, orphaned from its prompt.
 */
export async function clearConversation(kind: ConvKind, id: number, origin: string | null = null): Promise<void> {
  const key = convKey(kind, id);
  streamStore.stop(key);
  await withTranscriptSync(api.container(kind, id), key, origin).clearMessages();
  streamStore.clear(key);
}

/** What a prompt's toolbar offers; `here` is absent on the latest turn (nothing to drop). */
export interface PromptRewindActions {
  here?: () => void;
  edit: () => void;
}

export interface UseConversationOptions {
  kind: ConvKind;
  id: number;
  address?: { publicId: string; slug: string };
  /** The composer feeding this conversation (see useComposerInput). */
  composer: ComposerInput;
  /**
   * Built-ins only this surface handles. Commands every persisted conversation
   * shares (notes, reminders, memory, role, clear) are dispatched here first.
   */
  onCommand: (name: string, argument: string) => Promise<void>;
  /** Refresh the sidebar and container after the transcript changes. */
  onUpdated: () => void;
  /** Refresh the sidebar Reminders section after a set / cancel / done. */
  onRemindersChanged?: () => void;
  /** Persist a role change for this conversation (null = default). */
  onSetRole?: (roleName: string | null) => Promise<void>;
  /**
   * Set while the conversation is viewed from the workspace panel: each turn
   * carries the workspace (and open file) so the model sees them.
   */
  workspaceContext?: WorkspaceTurnContext | null;
  /** Topic-only: post the notes pad as a GitHub issue comment. */
  onPostComment?: UseNotesDraftOptions["onPostComment"];
  /** Bump to refetch the transcript (something changed it outside this view). */
  reloadSignal?: number;
}

export interface Conversation {
  linkError: string | null;
  streamKey: string;
  persisted: Message[];
  setPersisted: Dispatch<SetStateAction<Message[]>>;
  loadingOlder: boolean;
  /** Older history exists above the loaded window. */
  hasOlder: boolean;
  /** Persisted window merged with the live buffered turn. */
  messages: Message[];
  /** `messages` minus rows pending an undoable delete. */
  visibleMessages: Message[];
  streaming: boolean;
  /** Messages sent while the turn runs, waiting for its next model round. */
  queued: string[];
  pendingContent: string;
  /** The model's thinking for the in-flight round, streamed ahead of its reply. */
  pendingReasoning: string;
  /** The prompt to offer a Retry on, when the transcript ends on an error. */
  retryableId: number | null;
  userHistory: string[];
  scrollRef: ChatScroll["scrollRef"];
  onScroll: ChatScroll["onScroll"];
  attachments: ComposerAttachments;
  deletion: Pick<MessageDeletion, "pendingDeletes" | "requestDeleteMessage" | "undoDelete">;
  compaction: {
    /** True while a `/compact` summary is being generated. */
    compacting: boolean;
    /** Id of the newest compaction marker; older rows are hidden from the model. */
    markerId: number | null;
    /** Summarise the conversation so far (`/compact [focus]`). */
    run: (instructions?: string) => Promise<void>;
  };
  /** Tool calls the turn is parked on, awaiting the user's answer. */
  approvals: ApprovalsController;
  /** The last answer's suggested replies while nothing else is in flight (Tab in the composer). */
  offeredReplies: string[];
  notes: NotesDraftController;
  /** In-place edits of assistant replies. */
  replyEdit: ReplyEditController;
  reminders: RemindersController;
  /** The turn index and scroll position behind the transcript timeline rail. */
  timeline: TurnTimeline;
  /** Return the conversation to an earlier turn (preview → confirm → undo grace). */
  rewind: RewindController;
  /** Rewind actions for a prompt that opens a turn, or undefined when unavailable. */
  rewindActions: (m: Message) => PromptRewindActions | undefined;
  /** Whether the composer's role picker is open (a bare `/role` opens it). */
  roleOpen: boolean;
  setRoleOpen: Dispatch<SetStateAction<boolean>>;
  send: () => Promise<void>;
  sendSuggestion: (text: string) => void;
  retryTurn: (m: Message) => void;
  stop: () => void;
  /** Append a local-only system note to the transcript (not persisted). */
  systemNote: (content: string) => void;
}

/**
 * The streaming conversation behind a persisted container (a topic or a flat
 * chat): message window, live stream choreography, send / retry / stop, the
 * notes pad, reminders and the slash commands both surfaces share. Surfaces keep
 * their own markup and dispatch their own extra commands via `onCommand`.
 */
export function useConversation({
  kind,
  id,
  address,
  composer,
  onCommand,
  onUpdated,
  onRemindersChanged,
  onSetRole,
  workspaceContext,
  onPostComment,
  reloadSignal,
}: UseConversationOptions): Conversation {
  const confirmAction = useConfirm();
  // Its transcript mutations tell the other copies (panes side by side).
  const tabId = useTabId();
  const containerApi = useMemo(
    () => withTranscriptSync(api.container(kind, id), convKey(kind, id), tabId),
    [kind, id, tabId],
  );
  const handledCommands = useMemo(() => commandsForSurface(kind), [kind]);
  const fetchPage = useCallback(
    (opts: { limit: number; beforeId?: number }) => containerApi.listMessages(opts),
    [containerApi],
  );
  const win = useWindowedMessages({ fetchPage });
  const { persisted, setPersisted, loadingOlder } = win;
  const {
    pendingAttachments,
    uploadingCount,
    attachmentError,
    uploadFiles,
    removeAttachment,
  } = usePendingAttachments({
    draftKey: convKey(kind, id),
    upload: (file) => containerApi.uploadAttachment(file),
  });
  const { pendingDeletes, hiddenIds, requestDeleteMessage, undoDelete } = useMessageDeletion({
    resetKey: id,
    deleteMessage: (mid) => containerApi.deleteMessage(mid),
    setPersisted,
  });
  const [roleOpen, setRoleOpen] = useState(false);
  const [compacting, setCompacting] = useState(false);
  // Set while we handle a user-initiated Stop so the streaming→done effect
  // skips its own reload and lets stop() own the (post-persist) refresh.
  const stoppingRef = useRef(false);

  // Subscribe to the global streaming store. The store owns the AbortController
  // and SSE handler so a stream survives switching conversations.
  const streamKey = convKey(kind, id);
  const { streaming, pendingContent, pendingReasoning, queued, buffered, hasSession } =
    useStreamView(streamKey);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<{ key: string; message: string } | null>(null);
  const messages = useMemo<Message[]>(
    () => (hasSession ? mergeConversation(persisted, buffered) : persisted),
    [persisted, buffered, hasSession],
  );
  const rewind = useRewind({
    resetKey: streamKey,
    rewind: (fromId, throughId) => containerApi.rewind(fromId, throughId),
    setPersisted,
    persistedRef: win.persistedRef,
    draft: composer.draft,
    setDraft: composer.setDraft,
    streaming,
    onSettled: () => {
      void win.reloadMessages();
      onUpdated();
    },
    onError: (message) => systemNote(message),
  });
  const rewound = rewind.hidden;
  const visibleMessages = useMemo<Message[]>(
    () => messages.filter((m) => !hiddenIds.has(m.id) && !inCut(m.id, rewound)),
    [messages, hiddenIds, rewound],
  );
  const compactionMarkerId = useMemo<number | null>(() => {
    for (let i = visibleMessages.length - 1; i >= 0; i--) {
      if (visibleMessages[i].kind === "compaction") return visibleMessages[i].id;
    }
    return null;
  }, [visibleMessages]);
  // The prompt to offer a Retry on: set only while the transcript ends on an
  // error notice and nothing is streaming.
  const retryableId = useMemo<number | null>(
    () => (streaming ? null : failedTurnUserMessageId(visibleMessages)),
    [visibleMessages, streaming],
  );

  // Reverse-infinite-scroll wiring lives in useWindowedMessages; bind the scroll
  // helpers back into the hook once useChatScroll has produced them.
  const { scrollRef, onScroll, captureTopAnchor, pinToBottom, pinnedRef } = useChatScroll(
    [messages, pendingContent, pendingReasoning],
    win.onReachTop,
  );
  const { bindScroll, reloadMessages } = win;
  useEffect(() => {
    bindScroll({ captureTopAnchor, pinToBottom });
  }, [bindScroll, captureTopAnchor, pinToBottom]);
  const linkTarget = useDiscussionTarget(kind, address?.publicId, address?.slug);
  const linkError = useMessageJump({
    target: linkTarget,
    ready: loadedKey === streamKey,
    resetKey: streamKey,
    scrollRef,
    prepare: win.ensureLoaded,
    unpin: () => { pinnedRef.current = false; },
  });

  const approvals = useApprovals({
    kind,
    id,
    streamKey,
    containerApi,
    streaming,
    onUpdated,
  });

  const timeline = useTurnTimeline({
    resetKey: streamKey,
    listTurns: containerApi.listTurns,
    scrollRef,
    messages: visibleMessages,
    streaming,
    ensureLoaded: win.ensureLoaded,
    hidden: rewound,
  });

  const turnIndexById = useMemo(
    () => new Map(timeline.turns.map((t, i) => [t.message_id, i])),
    [timeline.turns],
  );
  function rewindActions(m: Message): PromptRewindActions | undefined {
    const index = turnIndexById.get(m.id);
    if (index === undefined || streaming || rewind.pending) return undefined;
    const { turns } = timeline;
    return {
      here: index < turns.length - 1 ? () => rewind.start(turns, index, "rewind") : undefined,
      edit: () => rewind.start(turns, index, "edit"),
    };
  }

  const reminders = useReminders({
    container: kind,
    id,
    reload: reloadMessages,
    onRemindersChanged,
    systemNote,
  });

  const notes = useNotesDraft({
    container: kind,
    id,
    notesApi: containerApi.notes,
    appendMessages: (msgs) => {
      setPersisted((prev) => [...prev, ...msgs]);
      onUpdated();
    },
    startAppendAndAsk: (body, attachmentIds) =>
      void streamStore.start(
        streamKey,
        body,
        undefined,
        undefined,
        attachmentIds,
        workspaceContext ?? undefined,
      ),
    onPostComment,
    systemNote,
  });

  const replyEdit = useReplyEdit({
    resetKey: streamKey,
    editMessage: containerApi.editMessage,
    setPersisted,
    confirm: (message) => confirmAction({ message, confirmLabel: "Restore original" }),
    onSaved: onUpdated,
    onError: (message) => systemNote(message),
  });

  const userHistory = useMemo(
    () => persisted.filter((m) => m.role === "user").map((m) => m.content),
    [persisted],
  );

  // Load persisted history when the conversation changes.
  useEffect(() => {
    let cancelled = false;
    setLoadedKey(null);
    setHistoryError(null);
    void (async () => {
      const msgs = await win.fetchFirstPage();
      if (cancelled) return;
      win.applyFirstPage(msgs);
      setLoadedKey(streamKey);
      // If we just switched into a conversation whose session has already
      // finished, drop the buffered copy now that we have the canonical server
      // state.
      if (
        streamStore.hasSession(streamKey) &&
        !streamStore.isStreaming(streamKey)
      ) {
        const error = streamStore.requestError(streamKey);
        // A turn that ended while this view was closed: give back what it never read.
        restoreUnsent();
        streamStore.clear(streamKey);
        if (error) systemNote(`Error: ${error}`);
      }
    })().catch((reason) => {
      if (cancelled) return;
      win.applyFirstPage([]);
      setHistoryError({
        key: streamKey,
        message: `Could not load this discussion: ${reason instanceof Error ? reason.message : String(reason)}`,
      });
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [streamKey]);

  // When a stream finishes, refetch persisted messages and discard the
  // buffered turn.
  const prevStreamingRef = useRef(streaming);
  useEffect(() => {
    prevStreamingRef.current = streamStore.isStreaming(streamKey);
  }, [streamKey]);
  useEffect(() => {
    const wasStreaming = prevStreamingRef.current;
    prevStreamingRef.current = streaming;
    if (!wasStreaming || streaming) return;
    restoreUnsent();
    // A user-initiated Stop persists + reloads in stop(); don't double-fetch.
    if (stoppingRef.current) {
      stoppingRef.current = false;
      return;
    }
    let cancelled = false;
    const error = streamStore.requestError(streamKey);
    void (async () => {
      const msgs = await reloadMessages();
      if (cancelled || msgs === null) return;
      streamStore.clear(streamKey);
      if (error) systemNote(`Error: ${error}`);
      onUpdated();
    })();
    return () => {
      cancelled = true;
    };
    // `onUpdated` is left out on purpose: callers pass an inline callback, and
    // re-running on its identity would cancel the in-flight reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [streaming, streamKey]);

  // Another copy of this conversation (a pane beside) changed its transcript:
  // refetch the messages in place, keeping this copy's draft, attachments and
  // pending undo (a remount would drop them, and commit a pending delete).
  useEffect(
    () =>
      onSiblingChange(streamKey, tabId, () => {
        if (!streamStore.isStreaming(streamKey)) void reloadMessages();
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [streamKey, tabId],
  );

  const seenReloadSignal = useRef(reloadSignal);
  useEffect(() => {
    if (reloadSignal === seenReloadSignal.current) return;
    seenReloadSignal.current = reloadSignal;
    // A turn running in this view reloads when it ends; don't race it.
    if (streamStore.isStreaming(streamKey)) return;
    void reloadMessages();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reloadSignal]);

  function localMessage(role: "user" | "system", content: string): Message {
    return {
      id: nextSyntheticMessageId(),
      ...containerFields(kind, id),
      role,
      content,
      tool_calls: null,
      created_at: new Date().toISOString(),
    };
  }

  function systemNote(content: string): void {
    setPersisted((prev) => [...prev, localMessage("system", content)]);
  }

  // Echo a locally-handled slash command into the transcript as a user turn so
  // it stays visible and is recallable via ↑ history (these commands never hit
  // the backend, so they aren't persisted server-side).
  function echoCommand(content: string): void {
    setPersisted((prev) => [...prev, localMessage("user", content)]);
  }

  // While a turn runs, plain text goes to it: the model reads it at its next
  // round. Commands and attachments wait for the turn to end.
  function steerDraft(): void {
    const { draft, setDraft, parseCommand } = composer;
    const content = draft.trim();
    if (!content || pendingAttachments.length > 0 || parseCommand(content)) return;
    if (streamStore.steer(streamKey, content)) {
      setDraft("");
      pinToBottom();
    }
  }

  // Give back to the composer what a stopped, failed or parked turn never read.
  function restoreUnsent(): void {
    const unsent = streamStore.takeUnsent(streamKey);
    if (unsent) composer.setDraft((d) => (d.trim() ? `${unsent}\n\n${d}` : unsent));
    for (const attachment of streamStore.takeUnsentAttachments(streamKey)) {
      composerDraftStore.addAttachment(streamKey, attachment);
    }
  }

  async function send(): Promise<void> {
    // A composer plugin active for this conversation takes plain text instead (#634).
    const typed = composer.draft;
    const conversation = address ? { kind, id, publicId: address.publicId } : null;
    const command = Boolean(typed.trim() && composer.parseCommand(typed.trim()));
    const attachments = pendingAttachments.length > 0;
    const beforeOffer = () => {
      if (composer.speech.listening) composer.speech.stop();
    };
    if (await handOffDraft({ key: streamKey, text: typed, attachments, command, conversation, flush: rewind.flush, beforeOffer })) {
      pinToBottom();
      return;
    }
    // Read now, not from this render: the hand-off may have waited on a plugin.
    if (streamStore.isStreaming(streamKey)) {
      steerDraft();
      return;
    }
    const { draft, speech, parseCommand } = composer;
    const content = draft.trim();
    const hasAttachments = pendingAttachments.length > 0;
    if (!content && !hasAttachments) return;
    // The new prompt must land after a pending rewind's cut; if the cut didn't
    // happen, keep the draft rather than send it onto the old history. If the
    // conversation was closed (and maybe reopened) meanwhile, this draft is gone.
    if (!(await composerDraftStore.sameDraftAfter(streamKey, rewind.flush))) return;
    pinToBottom();
    if (speech.listening) speech.stop();

    const cmd = content ? parseCommand(content) : null;
    // Clear through the store, not this pane's setter: if this pane closed
    // during the flush while another copy stays, its lease has ended.
    if (cmd && handledCommands.has(cmd.name)) {
      composerDraftStore.takeSent(streamKey, { attachments: false });
      echoCommand(content);
      if (!(await runSharedCommand(cmd.name, cmd.argument))) {
        await onCommand(cmd.name, cmd.argument);
      }
      return;
    }
    const atts = composerDraftStore.takeSent(streamKey, { attachments: true });
    // The transcript keeps what was typed; the LLM receives the skill-expanded
    // prompt for this turn only.
    const resolved = resolveSkillPrompt(content, parseCommand);
    void streamStore.start(
      streamKey,
      resolved.content,
      resolved.promptOverride,
      atts,
      undefined,
      workspaceContext ?? undefined,
    );
  }

  function sendSuggestion(text: string): void {
    if (streaming || !text.trim()) return;
    pinToBottom();
    void rewind.flush().then((ok) => {
      if (ok) {
        void streamStore.start(
          streamKey,
          text.trim(),
          undefined,
          undefined,
          undefined,
          workspaceContext ?? undefined,
        );
      }
    });
  }

  /**
   * Replay a prompt whose turn ended in an error. The failed tail (partial
   * answer, tool rows, the error notice) is dropped locally right away and
   * deleted server-side by the retry, so the prompt is answered afresh instead
   * of piling a second copy onto the transcript.
   */
  function retryTurn(m: Message): void {
    if (streaming || m.id <= 0) return;
    pinToBottom();
    // Ids are monotonic, so "the failed tail" is everything above the prompt.
    // Client-side notes carry negative ids and are left alone.
    setPersisted((prev) => prev.filter((p) => p.id < m.id));
    streamStore.clear(streamKey);
    void rewind
      .flush()
      .then((ok) => {
        if (ok) {
          void streamStore.retry(
            streamKey,
            m.id,
            m.content,
            m.attachments,
            workspaceContext ?? undefined,
          );
        }
      });
  }

  function stop(): void {
    // Capture whatever the assistant has streamed so far, then cancel the
    // request. The backend persists only the *final* turn and each tool result
    // as it lands, neither of which runs once we disconnect — so we save the
    // partial reply and settle the tool calls still running as stopped
    // ourselves, instead of letting them vanish on the reload. stoppingRef
    // suppresses the streaming→done effect's reload so this handler owns the
    // post-persist refresh.
    const partial = streamStore.pendingContent(streamKey).trim();
    const reasoning = streamStore.pendingReasoning(streamKey).trim();
    stoppingRef.current = true;
    const stoppedCalls = streamStore.stop(streamKey);
    restoreUnsent();
    void (async () => {
      try {
        // The turn runs server-side independently of this stream: stop it
        // there too (saveStopped does as well, but only runs with a partial).
        await containerApi.stop();
        if (partial || stoppedCalls.length > 0) {
          await containerApi.saveStopped({
            ...(partial ? { content: `${partial}\n\n_(stopped)_` } : {}),
            ...(partial && reasoning ? { reasoning } : {}),
            ...(stoppedCalls.length > 0 ? { tool_call_ids: stoppedCalls } : {}),
          });
        }
      } catch {
        // best-effort — keep going to refresh whatever did persist
      } finally {
        await reloadMessages();
        streamStore.clear(streamKey);
        onUpdated();
      }
    })();
  }

  /** Handle a command both persisted surfaces share; false when it isn't one. */
  async function runSharedCommand(name: string, argument: string): Promise<boolean> {
    switch (name) {
      case "notes":
        await notes.openNotesPad();
        return true;
      case "reminder":
        reminders.setReminderModal({ note: argument });
        return true;
      case "reminder-cancel":
        await reminders.runReminderClear(false);
        return true;
      case "done":
        await reminders.runReminderClear(true);
        return true;
      case "memory-store":
        await runMemoryStore(argument);
        return true;
      case "memory-list":
        await runMemoryList();
        return true;
      case "memory-update":
        await runMemoryUpdate(argument);
        return true;
      case "role":
        await runRole(argument);
        return true;
      case "clear":
        await runClear();
        return true;
      case "compact":
        await runCompact(argument);
        return true;
      default:
        return false;
    }
  }

  async function runClear(): Promise<void> {
    if (
      !(await confirmAction({
        message: `Erase the entire transcript for this ${kind}?`,
        confirmLabel: "Erase transcript",
        variant: "danger",
      }))
    )
      return;
    try {
      await clearConversation(kind, id, tabId);
      setPersisted([]);
      onUpdated();
    } catch (err) {
      systemNote(`Clear failed: ${(err as Error).message}`);
    }
  }

  async function runCompact(instructions?: string): Promise<void> {
    if (compacting) return;
    if (streaming) {
      systemNote("Wait for the reply to finish before compacting.");
      return;
    }
    setCompacting(true);
    try {
      await containerApi.compact(instructions);
      await reloadMessages();
      pinToBottom();
      onUpdated();
    } catch (err) {
      systemNote(`Compaction failed: ${(err as Error).message}`);
    } finally {
      setCompacting(false);
    }
  }

  async function runMemoryStore(argument: string): Promise<void> {
    const parsed = parseMemoryStoreArg(argument);
    if (!parsed) return systemNote("Usage: `/memory-store [kind] <content>`");
    try {
      const mem = await api.memories.create(parsed);
      systemNote(`Saved memory #${mem.id} [${mem.kind}]. Manage in Settings → Memory.`);
    } catch (err) {
      systemNote(`Couldn't save memory: ${(err as Error).message}`);
    }
  }

  async function runMemoryList(): Promise<void> {
    try {
      const memories = await api.memories.list();
      systemNote(formatMemoryList(memories));
    } catch (err) {
      systemNote(`Couldn't list memories: ${(err as Error).message}`);
    }
  }

  async function runMemoryUpdate(argument: string): Promise<void> {
    const parsed = parseMemoryUpdateArg(argument);
    if (!parsed) return systemNote("Usage: `/memory-update <id> [kind] <content>`");
    const { id: memoryId, ...patch } = parsed;
    try {
      const mem = await api.memories.update(memoryId, patch);
      systemNote(`Updated memory #${mem.id} [${mem.kind}].`);
    } catch (err) {
      systemNote(`Couldn't update memory #${memoryId}: ${(err as Error).message}`);
    }
  }

  async function runRole(argument: string): Promise<void> {
    const arg = argument.trim();
    if (!arg) {
      setRoleOpen(true);
      return;
    }
    await rolesStore.ensureLoaded();
    const role = rolesStore.byName(arg);
    if (!role) {
      systemNote(`Unknown role "${arg}". Manage roles in Settings → Roles.`);
      return;
    }
    try {
      await onSetRole?.(role.is_default ? null : role.name);
      systemNote(`Assistant role set to "${role.name}".`);
    } catch (err) {
      systemNote(`Role change failed: ${(err as Error).message}`);
    }
  }

  return {
    streamKey,
    linkError: historyError?.key === streamKey ? historyError.message : linkError,
    persisted,
    setPersisted,
    loadingOlder,
    hasOlder: win.hasMoreOlder,
    messages,
    visibleMessages,
    streaming,
    queued: queued.map((q) => q.content),
    pendingContent,
    pendingReasoning,
    retryableId,
    userHistory,
    scrollRef,
    onScroll,
    attachments: {
      pending: pendingAttachments,
      uploadingCount,
      error: attachmentError,
      onFiles: uploadFiles,
      onRemove: removeAttachment,
    },
    deletion: { pendingDeletes, requestDeleteMessage, undoDelete },
    compaction: { compacting, markerId: compactionMarkerId, run: runCompact },
    approvals,
    offeredReplies: offeredSuggestions(visibleMessages, streaming || approvals.approvals.length > 0),
    notes,
    replyEdit,
    reminders,
    timeline,
    rewind,
    rewindActions,
    roleOpen,
    setRoleOpen,
    send,
    sendSuggestion,
    retryTurn,
    stop,
    systemNote,
  };
}
