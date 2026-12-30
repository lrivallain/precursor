import { useEffect, useState, type ComponentType } from "react";
import { ApprovalCards } from "./ApprovalCards";
import { CompactionMarker } from "./CompactContext";
import { ElicitationCards } from "./ElicitationCards";
import { MessageBubble } from "./MessageBubble";
import { MessagePluginActions } from "./MessagePluginActions";
import { QueuedMessages } from "./QueuedMessages";
import { SideChatLinks } from "./SideChatsSection";
import { ReasoningDisclosure } from "./ReasoningDisclosure";
import { ReplyEditor } from "./ReplyEditor";
import { SuggestedReplies } from "./SuggestedReplies";
import { ToolCallBubble } from "./ToolCallBubble";
import { offeredSuggestions, stripSuggestionBlock } from "../lib/suggestions";
import { parseToolMeta } from "../lib/toolMeta";
import type { MessageDeletion, PendingDelete } from "../lib/useMessageDeletion";
import { TURN_ANCHOR_ATTR } from "../lib/useTurnTimeline";
import type { Message, SideChatItem, ToolApproval, ToolApprovalDecision } from "../lib/types";
import { ArtifactCard, splitArtifactReply } from "./steps/ArtifactCard";
import { StepPlanTrace } from "./steps/StepPlanTrace";
import type { PromptRewindActions } from "../lib/useConversation";
import type { ReplyEditController } from "../lib/useReplyEdit";
import { discussionPermalink, messagePermalink } from "../lib/routes";
import type { ConversationRef } from "../lib/composerPlugins";
import {
  ASSISTANT_SENDER,
  messageKindSender,
  opensTurn,
  senderOf,
  useMessageKinds,
  type MessageKindIconProps,
} from "../lib/messageKinds";
import { authorOf } from "../lib/messageAuthors";
import { useReplyBadges } from "../lib/useReplyBadges";
import { SubSessionStrip } from "./SubSessionStrip";
import { ComposerPluginStrips } from "./ComposerPluginStrips";
import { WakeupBanner } from "./WakeupIndicator";

interface TranscriptMessageProps {
  message: Message;
  /** The topic or chat this transcript belongs to (permalinks, plugins' message actions). */
  conversation: ConversationRef;
  streaming: boolean;
  /** Offer Retry on this prompt (its turn ended in an error). */
  retryable: boolean;
  onRetry: (message: Message) => void;
  onDelete: (message: Message) => void;
  collapsible?: boolean;
  /** Hide the per-message agent badge when an enclosing group already shows one. */
  hideAgentBadge?: boolean;
  /** Above the latest compaction marker: kept for the reader, hidden from the model. */
  compacted?: boolean;
  /** A rewind being previewed would delete this row. */
  doomed?: boolean;
  /** First row a previewed rewind deletes: draw the cut line above it. */
  cutAbove?: boolean;
  /** Prompt of the turn the timeline marks as current. */
  current?: boolean;
  /** Rewind actions for a prompt that opens a turn (see useConversation.rewindActions). */
  rewindActions?: PromptRewindActions;
  /** Show the prompt's action toolbar without hovering. */
  revealActions?: boolean;
  /** Topic transcripts: start a side chat from an assistant reply. */
  onStartSideChat?: (message: Message) => void;
  /** Side chats started from this reply, linked under it. */
  sideChats?: SideChatItem[];
  /** In-place editing of assistant replies (also enables selection actions). */
  replyEdit?: ReplyEditController;
  /** A plugin speaks in this conversation: name the assistant's turns too. */
  namedSpeakers?: boolean;
  /** The badge a plugin's kind puts on this reply (`useReplyBadges`). */
  replyBadge?: ComponentType<MessageKindIconProps>;
}

/** One persisted-conversation row: a tool call, or a user/assistant/system bubble. */
export function TranscriptMessage(props: TranscriptMessageProps) {
  const { message: m, compacted, doomed, cutAbove } = props;
  useMessageKinds();
  const row = renderRow(props);
  if (row === null) return null;
  // A turn's prompt anchors the timeline rail (see useTurnTimeline).
  const anchor = opensTurn(m) && m.id > 0;
  if (!anchor && !compacted && !doomed && !cutAbove && !m.public_id) return row;
  const dim = doomed
    ? "opacity-35 grayscale transition-opacity"
    : compacted
      ? "opacity-55 transition-opacity hover:opacity-100"
      : undefined;
  return (
    <>
      {cutAbove && <RewindCutLine />}
      <div
        className={dim}
        data-message-link={m.public_id}
        tabIndex={m.public_id ? -1 : undefined}
        data-compacted={compacted && !doomed ? "" : undefined}
        {...(anchor ? { [TURN_ANCHOR_ATTR]: m.id } : {})}
      >
        {row}
      </div>
    </>
  );
}

export function RewindCutLine() {
  return (
    <div
      className="flex items-center gap-3 text-[11px] font-semibold text-amber-700 dark:text-amber-300"
      role="separator"
      aria-label="The conversation restarts here"
    >
      <span className="flex-1 border-t-2 border-dashed border-amber-500/70" />
      conversation restarts here
      <span className="flex-1 border-t-2 border-dashed border-amber-500/70" />
    </div>
  );
}

function renderRow({
  message: m,
  conversation,
  streaming,
  retryable,
  onRetry,
  onDelete,
  collapsible,
  hideAgentBadge,
  current,
  rewindActions,
  revealActions,
  onStartSideChat,
  sideChats,
  replyEdit,
  namedSpeakers,
  replyBadge,
}: TranscriptMessageProps) {
  if (m.kind === "compaction") {
    return (
      <CompactionMarker
        message={m}
        onUndo={!streaming && m.id > 0 ? () => onDelete(m) : undefined}
      />
    );
  }
  if (m.kind === "step_plan") return <StepPlanTrace content={m.content} />;
  if (m.kind === "live_question") {
    // The question the Live assistant answered unattended; the suggestion follows.
    return (
      <div className="px-3 pt-1 text-[12px] text-muted">
        <span className="font-medium">Question heard</span>
        <span className="mx-1">·</span>
        <span className="italic">{m.content}</span>
      </div>
    );
  }
  if (m.role === "tool") {
    const meta = parseToolMeta(m.tool_calls);
    return (
      <ToolCallBubble
        name={meta?.name ?? "(unknown)"}
        arguments={meta?.arguments ?? "{}"}
        content={meta?.pending ? null : m.content}
        isError={Boolean(meta?.is_error)}
        pending={Boolean(meta?.pending)}
        stopped={Boolean(meta?.stopped)}
        link={meta?.link}
      />
    );
  }
  // Hide assistant turns that only emitted tool calls (no text): the tool
  // bubbles below carry the meaningful content. What the model thought before
  // reaching for them still gets its collapsed row.
  if (m.role === "assistant" && !m.content.trim() && m.tool_calls) {
    const thinking = m.reasoning?.trim();
    return thinking ? <ReasoningDisclosure reasoning={thinking} className="px-3" /> : null;
  }
  const canDelete =
    !streaming && m.id > 0 && (m.role === "user" || m.role === "assistant");
  const reply = m.role === "assistant" && m.id > 0 && !m.kind && !m.is_error;
  const sideChatSource = Boolean(onStartSideChat) && reply;
  const editable = Boolean(replyEdit) && reply && !streaming;
  const editing = replyEdit && replyEdit.editingId === m.id;
  // A deliverable marked by the model in a plan discussion is laid out as a card
  // rather than as raw marker comments.
  const split = m.role === "assistant" && !m.kind && !m.is_error ? splitArtifactReply(m.content) : null;
  const sender = senderOf(m, namedSpeakers);
  const card = split ? (
    <ArtifactCard messageId={m.id} artifact={split.artifact} complete={split.complete} />
  ) : undefined;
  return (
    <MessageBubble
      permalink={m.public_id ? messagePermalink(discussionPermalink(conversation.kind, conversation.publicId), m.public_id) : undefined}
      role={m.role}
      content={split ? split.text : m.content}
      senderLabel={sender?.label}
      senderIcon={sender?.icon}
      author={authorOf(m, replyBadge)}
      reasoning={m.reasoning}
      attachments={m.attachments}
      collapsible={collapsible}
      agentSessionId={hideAgentBadge ? undefined : m.agent_session_id}
      createdAt={m.created_at}
      model={m.model}
      provider={m.provider}
      elapsedMs={m.elapsed_ms}
      isError={m.is_error}
      onRetry={retryable ? () => onRetry(m) : undefined}
      onDelete={canDelete ? () => onDelete(m) : undefined}
      highlighted={current}
      onRewindHere={rewindActions?.here}
      onEditResend={rewindActions?.edit}
      revealActions={revealActions && Boolean(rewindActions)}
      onStartSideChat={sideChatSource && !split ? () => onStartSideChat?.(m) : undefined}
      quotableId={!split && (sideChatSource || (replyEdit && reply)) ? m.id : undefined}
      onEditReply={editable && !editing && !split ? () => replyEdit?.start(m.id) : undefined}
      editor={
        editing ? (
          <ReplyEditor
            content={m.content}
            selection={replyEdit.selection}
            saving={replyEdit.saving}
            error={replyEdit.error}
            onSave={(content) => void replyEdit.save(content)}
            onCancel={replyEdit.cancel}
          />
        ) : undefined
      }
      pluginActions={<MessagePluginActions message={m} conversation={conversation} />}
      edited={
        reply && m.original_content != null
          ? {
              at: m.edited_at,
              original: m.original_content,
              onRestore: editable ? () => void replyEdit?.restoreOriginal(m) : undefined,
            }
          : undefined
      }
      footer={
        card || (sideChats && sideChats.length > 0) ? (
          <>
            {card}
            {sideChats && sideChats.length > 0 && <SideChatLinks items={sideChats} />}
          </>
        ) : undefined
      }
    />
  );
}

interface TranscriptTailProps {
  visibleMessages: Message[];
  streaming: boolean;
  pendingContent: string;
  pendingReasoning: string;
  /** Messages sent during the turn, not yet read by the model. */
  queued?: string[];
  onPickSuggestion: (text: string) => void;
  onStop: () => void;
  /** Tool calls the turn is parked on. */
  approvals?: ToolApproval[];
  onDecideApproval?: (approval: ToolApproval, decision: ToolApprovalDecision) => Promise<void>;
  /** A plugin speaks in this conversation: name the reply being written too. */
  namedSpeakers?: boolean;
}

/** The live reply while streaming, otherwise the last answer's suggestion chips. */
export function TranscriptTail({
  visibleMessages,
  streaming,
  pendingContent,
  pendingReasoning,
  queued = [],
  onPickSuggestion,
  onStop,
  approvals,
  onDecideApproval,
  namedSpeakers,
}: TranscriptTailProps) {
  // The reply being written answers the latest turn.
  const replyBadge = useReplyBadges(visibleMessages).pending;
  if (streaming) {
    return (
      <>
        <MessageBubble
          role="assistant"
          senderLabel={namedSpeakers ? ASSISTANT_SENDER.label : undefined}
          author={authorOf({ role: "assistant", kind: null }, replyBadge)}
          content={stripSuggestionBlock(pendingContent)}
          reasoning={pendingReasoning}
          pending
          onStop={onStop}
        />
        <QueuedMessages items={queued} />
      </>
    );
  }
  if (approvals && approvals.length > 0 && onDecideApproval) {
    return <ApprovalCards approvals={approvals} onDecide={onDecideApproval} />;
  }
  const offered = offeredSuggestions(visibleMessages, false);
  if (offered.length > 0) {
    return <SuggestedReplies items={offered} onPick={onPickSuggestion} />;
  }
  return null;
}

function removedLabel(message: Message): string {
  if (message.kind === "compaction") return "Compaction summary";
  const sender = messageKindSender(message.kind);
  if (sender) return `${sender.label} message`;
  if (message.kind === "wakeup") return "Wake-up prompt";
  if (message.kind === "sub_session") return "Sub-session report";
  if (message.role === "user") return "Your message";
  return message.role === "assistant" ? "Assistant reply" : "Message";
}

/**
 * What sits above the composer: the tool servers' questions, the paused banner, the
 * sub-sessions, the plugins' strips and the undo-delete rows.
 */
export function ComposerNotices({
  deletion,
  conversation,
}: {
  deletion: Pick<MessageDeletion, "pendingDeletes" | "undoDelete">;
  conversation: { kind: "topic" | "chat"; id: number; publicId: string };
}) {
  return (
    <>
      <ElicitationCards kind={conversation.kind} id={conversation.id} />
      <WakeupBanner kind={conversation.kind} id={conversation.id} />
      <SubSessionStrip publicId={conversation.publicId} />
      <ComposerPluginStrips conversation={conversation} />
      <UndoDeleteToasts deletion={deletion} />
    </>
  );
}

/** One undo row per message awaiting its delete-grace timeout. */
export function UndoDeleteToasts({
  deletion,
}: {
  deletion: Pick<MessageDeletion, "pendingDeletes" | "undoDelete">;
}) {
  const latest = deletion.pendingDeletes[deletion.pendingDeletes.length - 1];
  return (
    <>
      {/* Always mounted: screen readers skip a live region inserted along with
          its text. Out of flow, so it adds no gap to the composer stack. */}
      <span className="sr-only" role="status">
        {latest ? `${removedLabel(latest.message)} removed. Undo is available for a few seconds.` : ""}
      </span>
      {deletion.pendingDeletes.length > 0 && (
        <div className="flex flex-col gap-1">
          {deletion.pendingDeletes.map((p) => (
            <UndoDeleteToast
              key={p.message.id}
              pending={p}
              onUndo={() => deletion.undoDelete(p.message.id)}
            />
          ))}
        </div>
      )}
    </>
  );
}

function UndoDeleteToast({ pending, onUndo }: { pending: PendingDelete; onUndo: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const handle = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(handle);
  }, []);
  const seconds = Math.max(0, Math.ceil((pending.expiresAt - now) / 1000));
  const label = removedLabel(pending.message);
  return (
    <div className="flex items-center justify-between gap-3 px-3 py-1.5 rounded border border-border bg-surface text-xs">
      <span className="text-muted truncate">
        {label} removed · undo in {seconds}s
      </span>
      <button
        type="button"
        onClick={onUndo}
        className="text-accent hover:underline shrink-0"
        aria-label={`Undo: restore ${label.toLowerCase()}`}
      >
        Undo
      </button>
    </div>
  );
}
