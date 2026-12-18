import { useEffect, useRef, useState, type ComponentType, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  History,
  Mail,
  MessageSquarePlus,
  Paperclip,
  Pencil,
  PenLine,
  RotateCcw,
  StopCircle,
  Timer,
  Trash2,
} from "lucide-react";
import { api } from "../lib/api";
import { copyFormatted } from "../lib/emailHtml";
import { matchBuiltinCommand } from "../lib/commands";
import { useSkills } from "../lib/skillsStore";
import { errorNoticeBody, isErrorNotice } from "../lib/systemNotice";
import type { Attachment, MessageRole, Skill } from "../lib/types";
import type { MessageKindIconProps } from "../lib/messageKinds";
import type { RowAuthor } from "../lib/messageAuthors";
import { AuthorIcon, useAuthorEdge } from "./MessageAuthor";
import { parseStepPlanNote } from "../lib/stepPlans";
import { Markdown } from "./Markdown";
import { StepPlanLink, StepPlanNoteHeader } from "./steps/StepPlanNoteHeader";
import { MessageMeta, formatTimestamp } from "./MessageMeta";
import { ReasoningDisclosure } from "./ReasoningDisclosure";
import { AttachmentPreview } from "./AttachmentPreview";
import { CopyMessageLink } from "./CopyMessageLink";

interface Props {
  role: MessageRole;
  content: string;
  senderLabel?: string;
  /** Drawn before the sender label (a plugin's logo for its message kind). */
  senderIcon?: ComponentType<MessageKindIconProps>;
  /** Who wrote the row: the icon in the bubble's corner and the colour of its edge. */
  author?: RowAuthor;
  // For assistant turns: the model's thinking, shown in a collapsed area above
  // the reply (streaming in while the turn is pending).
  reasoning?: string | null;
  pending?: boolean;
  attachments?: Attachment[];
  onDelete?: () => void;
  permalink?: string;
  // When provided on a pending assistant bubble, renders an inline Stop button
  // so the user can cancel the in-flight request from where they're looking.
  onStop?: () => void;
  // When true, renders the (repeated automation) prompt collapsed by default
  // with a toggle to reveal it, freeing room for the generated content.
  collapsible?: boolean;
  // Set when this turn was posted by an Agents-mode session — renders a badge
  // that deep-links back to /agents/{id}.
  agentSessionId?: number | null;
  // ISO timestamp the message was created — rendered as a subtle time label.
  createdAt?: string;
  // For assistant turns: the LLM model id that produced the answer.
  model?: string | null;
  provider?: string | null;
  // For assistant turns: wall-clock generation time in milliseconds.
  elapsedMs?: number | null;
  // For SYSTEM turns: force the failure styling even without an `Error: `
  // prefix (client-side command failures, which are never persisted).
  isError?: boolean;
  // For USER turns: set when the turn this prompt started ended in an error —
  // renders a Retry control that replays this exact prompt.
  onRetry?: () => void;
  /** The prompt of the turn the timeline marks as current. */
  highlighted?: boolean;
  /** Prompt actions: preview a rewind keeping this turn ("here") or re-editing it. */
  onRewindHere?: () => void;
  onEditResend?: () => void;
  /** Keep the action toolbar visible without hovering (the selected prompt). */
  revealActions?: boolean;
  /** Assistant replies in a topic: start a side chat seeded with this reply. */
  onStartSideChat?: () => void;
  /** Rendered under the bubble's meta row (e.g. links to side chats). */
  footer?: ReactNode;
  /** Marks the content as a reply selection actions can act on (see SelectionActions). */
  quotableId?: number;
  /** Assistant replies: edit this reply in place. */
  onEditReply?: () => void;
  /** Replaces the rendered content while the reply is being edited. */
  editor?: ReactNode;
  /** Set when the user edited this reply: the model's original, restorable. */
  edited?: { at?: string | null; original: string; onRestore?: () => void };
  /** Plugins' buttons, after the copy buttons (`MessagePluginActions`); shown even without text. */
  pluginActions?: ReactNode;
}

const roleLabel: Record<MessageRole, string> = {
  user: "You",
  assistant: "Assistant",
  system: "System",
  tool: "Tool",
};

/**
 * If a user message starts with `/<skill-name>` and that skill exists,
 * return the matched skill + the remaining argument. Otherwise null.
 */
function matchSkillInvocation(
  content: string,
  skills: Skill[],
): { skill: Skill; argument: string } | null {
  const m = content.match(/^\/([a-z][a-z0-9-]*)(?:\s+([\s\S]*))?$/i);
  if (!m) return null;
  const skill = skills.find((s) => s.name === m[1].toLowerCase());
  if (!skill) return null;
  return { skill, argument: (m[2] ?? "").trim() };
}

export function MessageBubble({ role, content, senderLabel, senderIcon, author: rowAuthor, reasoning, pending, attachments, onDelete, permalink, onStop, collapsible, agentSessionId, createdAt, model, provider, elapsedMs, isError, onRetry, highlighted, onRewindHere, onEditResend, revealActions, onStartSideChat, footer, quotableId, onEditReply, editor, edited, pluginActions }: Props) {
  const isUser = role === "user";
  const skills = useSkills();
  const skillInvocation =
    isUser && !pending ? matchSkillInvocation(content, skills) : null;
  const builtinCommand =
    isUser && !pending && !skillInvocation ? matchBuiltinCommand(content) : null;
  const showThinking = pending && !content;
  const planNote = isUser && !pending ? parseStepPlanNote(content) : null;
  // A filed plan output is laid out as a document, not as a message.
  const author = planNote ? undefined : rowAuthor;
  const edge = useAuthorEdge(author, isUser ? "right" : "left");
  const thinking = role === "assistant" ? reasoning?.trim() ?? "" : "";
  const imageAttachments = (attachments ?? []).filter((a) => a.mime.startsWith("image/"));
  const fileAttachments = (attachments ?? []).filter((a) => !a.mime.startsWith("image/"));
  // The bubble opens on its text (no thinking row, attachments, command or editor):
  // only then does the icon's float need adding to its width (index.css).
  const textFirst = !thinking && !showThinking && !skillInvocation && !builtinCommand && !editor && !attachments?.length;
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState<null | "text" | "md" | "html">(null);
  const [showOriginal, setShowOriginal] = useState(false);
  const contentRef = useRef<HTMLDivElement>(null);
  // Live elapsed time while this turn is in flight — runs through the whole
  // pending phase so it counts up during "Thinking…" and keeps ticking as the
  // answer streams in, then is replaced by the persisted elapsed_ms.
  const liveElapsed = useStopwatch(Boolean(pending));

  // Copy the rendered text (markdown stripped), the raw markdown source, or
  // email-safe HTML for replies and filed plan outputs.
  const flashCopied = (kind: "text" | "md" | "html") => {
    setCopied(kind);
    window.setTimeout(() => setCopied(null), 1200);
  };
  const copyTo = async (kind: "text" | "md") => {
    const value =
      kind === "md"
        ? content
        : (contentRef.current?.textContent ?? content).trim();
    try {
      await navigator.clipboard.writeText(value);
      flashCopied(kind);
    } catch {
      // Clipboard may be unavailable (e.g. insecure context); fail silently.
    }
  };
  const copyHtml = async () => {
    if (contentRef.current && (await copyFormatted(contentRef.current, planNote?.body ?? content))) {
      flashCopied("html");
    }
  };
  const showActions =
    !pending && !editor && !!content && (role === "assistant" || isUser || onDelete);

  // SYSTEM rows are out-of-band notices. An *acknowledgement* (e.g. "Run now
  // accepted") reads as a compact green confirmation; a *failure* (a provider
  // rejection, a tool-round cap) reads as red so a dead turn is never mistaken
  // for a successful one. Multi-line notes (e.g. the `/memory-list` table)
  // render as Markdown so lists and tables stay readable.
  if (role === "system") {
    const failed = isErrorNotice({ content, is_error: isError });
    const body = failed ? errorNoticeBody(content) : content;
    const tone = failed
      ? "border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300"
      : "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
    if (body.includes("\n")) {
      return (
        <div className="flex flex-col items-end gap-1">
          <div className={`max-w-full overflow-x-auto rounded-lg border px-3 py-2 ${tone}`}>
            {failed && <ErrorNoticeLabel />}
            <Markdown className="text-sm leading-relaxed">{body}</Markdown>
          </div>
        </div>
      );
    }
    return (
      <div className="flex flex-col items-end gap-1">
        <div
          className={`inline-flex items-start gap-1.5 max-w-full rounded-lg border px-3 py-1.5 text-sm ${tone}`}
          role={failed ? "alert" : undefined}
        >
          {failed ? (
            <AlertTriangle size={14} className="mt-0.5 shrink-0 text-red-500" />
          ) : (
            <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-emerald-500" />
          )}
          <span className="min-w-0 break-words">{body}</span>
        </div>
      </div>
    );
  }

  // Collapsible automation prompt: a repeated scheduled-run prompt. Collapsed by
  // default to a one-line summary so generated content gets the room.
  if (collapsible && !pending) {
    const firstLine = content.split("\n", 1)[0];
    const preview =
      firstLine.length > 80 ? `${firstLine.slice(0, 80)}…` : firstLine;
    return (
      <div
        className="flex flex-col items-end gap-1 group min-w-0"
      >
        <SenderLabel label={senderLabel ?? roleLabel[role]} icon={senderIcon} />
        <div className="relative rounded-lg border border-border bg-accent/10 max-w-full" style={edge}>
          {(permalink || onDelete) && (
            <div className="hover-reveal absolute -top-2 -left-2 z-10 flex items-center gap-1 rounded-full bg-surface border border-border px-1 py-0.5 opacity-0 shadow-sm transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
              {permalink && <CopyMessageLink path={permalink} />}
              {onDelete && (
                <button
                  type="button"
                  onClick={onDelete}
                  className="p-1 rounded-full text-muted hover:text-red-500"
                  aria-label="Delete message"
                  data-tooltip="Delete message"
                >
                  <Trash2 size={12} />
                </button>
              )}
            </div>
          )}
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            className="flex items-center gap-1.5 w-full px-3 py-1.5 text-left text-sm text-muted hover:text-text"
            aria-expanded={expanded}
          >
            {expanded ? (
              <ChevronDown size={14} className="shrink-0" />
            ) : (
              <ChevronRight size={14} className="shrink-0" />
            )}
            <span className="text-[11px] uppercase tracking-wide shrink-0">
              Prompt
            </span>
            {!expanded && (
              <span className="truncate min-w-0 text-text/70 font-normal normal-case">
                {preview}
              </span>
            )}
            {author && <AuthorIcon author={author} className="ml-auto" />}
          </button>
          {expanded && (
            <div className="px-3 pb-2 -mt-0.5">
              <Markdown className="text-sm leading-relaxed">
                {content || "\u200B"}
              </Markdown>
            </div>
          )}
          {onRetry && (
            <div className="px-3 pb-2">
              <RetryButton onRetry={onRetry} />
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div
      className={`group flex flex-col gap-1 min-w-0 ${isUser ? "items-end" : "items-start"} ${planNote ? "w-full" : ""}`}
    >
      <div className="flex items-center gap-2">
        <SenderLabel label={senderLabel ?? roleLabel[role]} icon={senderIcon} />
        {agentSessionId != null && <AgentExchangeBadge agentSessionId={agentSessionId} />}
      </div>
      <div
        className={`relative ${planNote ? "p-4 sm:p-5" : "px-3 py-2"} rounded-lg border ${
          onRetry ? "border-red-500/40" : "border-border"
        } ${planNote ? "section-steps step-plan-document" : isUser ? "bg-accent/10" : "bg-surface"} max-w-full ${planNote ? "w-full" : ""} ${author ? "message-author-bubble" : ""}`}
        style={edge}
        data-author-side={author ? (isUser ? "end" : "start") : undefined}
        data-author-text-first={author && textFirst ? "" : undefined}
        data-testid={planNote ? "step-plan-output" : undefined}
      >
        {author && <AuthorIcon author={author} className="message-author-icon" />}
        {highlighted && (
          // Ties the prompt to the timeline rail's blue (current) dash.
          <span
            aria-hidden
            className="pointer-events-none absolute -right-2.5 top-1.5 bottom-1.5 w-[3px] rounded-full bg-accent"
          />
        )}
        {(showActions || permalink) && (
          <div
            className={`hover-reveal absolute -bottom-3 ${
              isUser ? "left-2" : "right-2"
            } z-10 flex items-center gap-1 rounded-full bg-surface border border-border px-1 py-0.5 shadow-sm transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 ${revealActions ? "opacity-100" : "opacity-0"}`}
          >
            {permalink && <CopyMessageLink path={permalink} />}
            {showActions && (role === "assistant" || isUser) && (
              <>
                <button
                  type="button"
                  onClick={() => copyTo("text")}
                  className="p-1 rounded-full text-muted hover:text-accent"
                  aria-label="Copy message"
                  data-tooltip="Copy message"
                >
                  {copied === "text" ? (
                    <Check size={12} className="text-emerald-500" />
                  ) : (
                    <Copy size={12} />
                  )}
                </button>
                {(role === "assistant" || planNote != null) && (
                  <button
                    type="button"
                    onClick={() => void copyHtml()}
                    className="p-1 rounded-full text-muted hover:text-accent"
                    aria-label="Copy formatted"
                    data-tooltip={"Copy formatted\nKeeps its layout when pasted into an email or a document"}
                  >
                    {copied === "html" ? (
                      <Check size={12} className="text-emerald-500" />
                    ) : (
                      <Mail size={12} />
                    )}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => copyTo("md")}
                  className="p-1 rounded-full text-muted hover:text-accent"
                  aria-label="Copy raw markdown"
                  data-tooltip="Copy raw markdown"
                >
                  {copied === "md" ? (
                    <Check size={12} className="text-emerald-500" />
                  ) : (
                    <Code2 size={12} />
                  )}
                </button>
              </>
            )}
            {/* Not tied to the text: an artifact-only reply or a file-only prompt still offers them. */}
            {!pending && !editor && pluginActions}
            {showActions && onStartSideChat && (
              <button
                type="button"
                onClick={onStartSideChat}
                className="p-1 rounded-full text-muted hover:text-accent"
                aria-label="Start a chat from this reply"
                data-tooltip={"Start a chat from this reply\nDiscuss it on the side, without adding to this topic"}
              >
                <MessageSquarePlus size={12} />
              </button>
            )}
            {showActions && onEditReply && (
              <button
                type="button"
                onClick={onEditReply}
                className="p-1 rounded-full text-muted hover:text-accent"
                aria-label="Edit reply"
                data-tooltip={"Edit reply\nLater turns use your version; the original stays restorable"}
              >
                <PenLine size={12} />
              </button>
            )}
            {showActions && onRewindHere && (
              <button
                type="button"
                onClick={onRewindHere}
                className="p-1 rounded-full text-muted hover:text-amber-500"
                aria-label="Rewind here"
                data-tooltip={"Rewind here\nKeep this turn and drop the later ones"}
              >
                <History size={12} />
              </button>
            )}
            {showActions && onEditResend && (
              <button
                type="button"
                onClick={onEditResend}
                className="p-1 rounded-full text-muted hover:text-accent"
                aria-label="Edit and resend"
                data-tooltip={"Edit & resend\nDrop this turn and the later ones, and edit this prompt"}
              >
                <Pencil size={12} />
              </button>
            )}
            {showActions && onDelete && (
              <button
                type="button"
                onClick={onDelete}
                className="p-1 rounded-full text-muted hover:text-red-500"
                aria-label="Delete message"
                data-tooltip="Delete message"
              >
                <Trash2 size={12} />
              </button>
            )}
          </div>
        )}
        {thinking && (
          // Rendered ahead of both branches below so it keeps its open state
          // when the reply starts streaming in after the thinking.
          <ReasoningDisclosure
            reasoning={thinking}
            live={showThinking}
            className={showThinking ? "mb-1" : "mb-1.5"}
          />
        )}
        {showThinking ? (
          <div className="flex items-center gap-2 text-sm text-muted">
            <ThinkingDots />
            {/* The disclosure above already says so once the model thinks aloud. */}
            {!thinking && <span className="italic">Thinking…</span>}
            <Chronometer ms={liveElapsed} />
            {onStop && (
              <button
                type="button"
                onClick={onStop}
                className="ml-1 inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[11px] text-muted hover:text-red-500 hover:border-red-500/50"
                aria-label="Stop generation"
                data-tooltip="Stop generation"
              >
                <StopCircle size={12} />
                Stop
              </button>
            )}
          </div>
        ) : skillInvocation ? (
          <SkillInvocation
            skill={skillInvocation.skill}
            argument={skillInvocation.argument}
          />
        ) : builtinCommand ? (
          <CommandInvocation
            name={builtinCommand.name}
            argument={builtinCommand.argument}
          />
        ) : editor ? (
          editor
        ) : (
          <>
            {imageAttachments.length > 0 && (
              <div className="mb-1.5 flex flex-wrap gap-1.5">
                {imageAttachments.map((a) => (
                  <AttachmentPreview
                    key={a.id}
                    attachment={a}
                    url={api.attachments.url(a.id)}
                    className="block"
                  >
                    <img
                      src={api.attachments.url(a.id)}
                      alt={a.original_filename || ""}
                      className="max-w-[18rem] max-h-64 rounded border border-border object-contain bg-bg"
                    />
                  </AttachmentPreview>
                ))}
              </div>
            )}
            {fileAttachments.length > 0 && (
              <div className="mb-1.5 flex flex-wrap gap-1.5">
                {fileAttachments.map((a) => (
                  <AttachmentPreview
                    key={a.id}
                    attachment={a}
                    url={api.attachments.url(a.id)}
                    className="inline-flex items-center gap-1.5 rounded border border-border bg-bg px-2 py-1 text-xs hover:bg-surface"
                  >
                    <Paperclip size={12} />
                    <span className="max-w-[16rem] truncate">
                      {a.original_filename || `attachment-${a.id}`}
                    </span>
                  </AttachmentPreview>
                ))}
              </div>
            )}
            {planNote && <StepPlanNoteHeader note={planNote} />}
            <div ref={contentRef} data-reply-id={quotableId}>
              <Markdown className="text-sm leading-relaxed" sourceAnnotated={quotableId != null}>
                {planNote ? planNote.body : content || "\u200B"}
              </Markdown>
            </div>
            {planNote && (
              <footer className="-mx-4 -mb-4 mt-5 border-t border-border px-4 py-2.5 sm:-mx-5 sm:-mb-5 sm:px-5" data-testid="step-plan-note-footer">
                <StepPlanLink note={planNote} />
              </footer>
            )}
            {pending && (
              <div className="mt-1 flex items-center gap-2 text-[11px] text-muted">
                <span className="italic">streaming…</span>
                <Chronometer ms={liveElapsed} />
                {onStop && (
                  <button
                    type="button"
                    onClick={onStop}
                    className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 hover:text-red-500 hover:border-red-500/50"
                    aria-label="Stop generation"
                    data-tooltip="Stop generation"
                  >
                    <StopCircle size={12} />
                    Stop
                  </button>
                )}
              </div>
            )}
          </>
        )}
        {onRetry && !pending && (
          <div className="mt-1.5 flex justify-end">
            <RetryButton onRetry={onRetry} />
          </div>
        )}
      </div>
      {!pending && (role === "user" || role === "assistant") && (
        <div className="flex items-center gap-1.5">
          <MessageMeta
            createdAt={createdAt}
            model={role === "assistant" ? model : null}
            provider={role === "assistant" ? provider : null}
            elapsedMs={role === "assistant" ? elapsedMs : null}
            align={isUser ? "end" : "start"}
          />
          {edited && (
            <button
              type="button"
              onClick={() => setShowOriginal((v) => !v)}
              aria-expanded={showOriginal}
              className="inline-flex items-center gap-1 rounded-full border border-border px-1.5 py-0.5 text-[10px] font-medium text-muted hover:border-accent hover:text-accent"
              data-tooltip={`Edited${edited.at ? ` ${formatTimestamp(edited.at)}` : ""}\n${showOriginal ? "Hide" : "Show"} the original reply`}
            >
              <PenLine size={10} />
              Edited
            </button>
          )}
        </div>
      )}
      {edited && showOriginal && (
        <OriginalReply
          original={edited.original}
          onRestore={edited.onRestore}
          onHide={() => setShowOriginal(false)}
        />
      )}
      {footer}
    </div>
  );
}

/** The model's answer before the user edited it, with a way back to it. */
function OriginalReply({
  original,
  onRestore,
  onHide,
}: {
  original: string;
  onRestore?: () => void;
  onHide: () => void;
}) {
  return (
    <div className="max-w-full rounded-lg border border-dashed border-amber-500/50 bg-amber-500/10 px-3 py-2">
      <div className="mb-1.5 flex items-center gap-2 text-[11px] text-amber-800 dark:text-amber-300">
        <PenLine size={11} className="shrink-0" />
        <span className="font-semibold uppercase tracking-wide">Original reply</span>
        <span className="text-amber-800/80 dark:text-amber-300/80">
          before your edit, no longer sent to the model
        </span>
        <span className="ml-auto flex items-center gap-1">
          {onRestore && (
            <button
              type="button"
              onClick={onRestore}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-bg hover:text-accent"
              data-tooltip="Put this version back and drop your edit"
            >
              <RotateCcw size={11} />
              Restore
            </button>
          )}
          <button
            type="button"
            onClick={onHide}
            className="rounded px-1.5 py-0.5 hover:bg-bg hover:text-text"
          >
            Hide
          </button>
        </span>
      </div>
      <div className="text-text/70">
        <Markdown className="text-sm leading-relaxed">{original}</Markdown>
      </div>
    </div>
  );
}

function SenderLabel({ label, icon: Icon }: { label: string; icon?: ComponentType<MessageKindIconProps> }) {
  return (
    <div className="flex items-center gap-1 text-[11px] uppercase tracking-wide text-muted">
      {Icon && <Icon size={12} className="shrink-0" />}
      {label}
    </div>
  );
}

/**
 * A prominent "Retry" control rendered on the prompt whose turn failed, so it
 * is unambiguous *which* prompt gets replayed. The retry drops the failed tail
 * (partial answer, tool rows, the error notice) and re-runs this exact turn.
 */
function RetryButton({ onRetry }: { onRetry: () => void }) {
  return (
    <button
      type="button"
      onClick={onRetry}
      className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-red-500/40 px-2 py-0.5 text-[11px] font-medium text-red-600 hover:bg-red-500/10 dark:text-red-300"
      data-tooltip="Replay this prompt — the failed reply is discarded"
    >
      <RotateCcw size={11} />
      Retry
    </button>
  );
}

/** The "Error" marker on a multi-line failure notice. */
function ErrorNoticeLabel() {
  return (
    <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide">
      <AlertTriangle size={12} className="shrink-0 text-red-500" />
      Error
    </div>
  );
}

/**
 * Count up wall-clock time while `active`, ticking ~10×/s. Returns the elapsed
 * milliseconds; resets to 0 when inactive. Used for the live "thinking"
 * chronometer on an in-flight assistant turn.
 */function useStopwatch(active: boolean): number {
  const [elapsed, setElapsed] = useState(0);
  const startRef = useRef<number | null>(null);

  useEffect(() => {
    if (!active) {
      startRef.current = null;
      setElapsed(0);
      return;
    }
    startRef.current = performance.now();
    setElapsed(0);
    const id = window.setInterval(() => {
      if (startRef.current != null) {
        setElapsed(performance.now() - startRef.current);
      }
    }, 100);
    return () => window.clearInterval(id);
  }, [active]);

  return elapsed;
}

/** A monospaced, live-updating seconds readout (e.g. "1.4s"). */
function Chronometer({ ms }: { ms: number }) {
  return (
    <span
      className="inline-flex items-center gap-1 font-mono tabular-nums text-muted/80"
      aria-label="Elapsed time"
    >
      <Timer size={11} className="shrink-0" />
      {(ms / 1000).toFixed(1)}s
    </span>
  );
}

export function AgentExchangeBadge({ agentSessionId }: { agentSessionId: number }) {
  return (
    <button
      type="button"
      onClick={() => {
        window.dispatchEvent(
          new CustomEvent("precursor:open-agent", { detail: { id: agentSessionId } }),
        );
      }}
      className="group inline-flex cursor-pointer items-center gap-1 rounded-full border border-violet-500/40 bg-violet-500/10 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-violet-600 hover:bg-violet-500/20 dark:text-violet-300"
      data-tooltip="Open the agent session"
    >
      <Bot size={11} />
      Agent
      <ArrowUpRight size={11} className="opacity-60 transition group-hover:opacity-100" />
    </button>
  );
}

function SkillInvocation({ skill, argument }: { skill: Skill; argument: string }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="text-sm leading-relaxed space-y-1">
      <div className="flex items-baseline gap-1 flex-wrap">
        <button
          type="button"
          onClick={() => setExpanded((e) => !e)}
          title={expanded ? "Hide skill instructions" : "Show skill instructions"}
          className="inline-flex items-center gap-0.5 font-mono text-accent hover:underline cursor-pointer"
        >
          {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          /{skill.name}
        </button>
        {argument && <span className="whitespace-pre-wrap break-words">{argument}</span>}
      </div>
      {expanded && (
        <div className="mt-1 border border-border rounded bg-bg/60 p-2 text-xs space-y-1">
          {skill.description && (
            <div className="text-muted italic">{skill.description}</div>
          )}
          <pre className="whitespace-pre-wrap break-words font-mono text-[11px] text-text/90">
            {skill.instructions}
          </pre>
        </div>
      )}
    </div>
  );
}

/**
 * Render a built-in slash command echoed into the transcript: the `/command`
 * name as a mono accent pill so it reads unmistakably as a command, with any
 * arguments following as plain text.
 */
function CommandInvocation({ name, argument }: { name: string; argument: string }) {
  return (
    <div className="flex items-center gap-1.5 flex-wrap text-sm leading-relaxed">
      <code className="inline-flex items-center rounded-md border border-accent/30 bg-accent/10 px-1.5 py-0.5 font-mono text-[0.8125rem] leading-none text-accent">
        /{name}
      </code>
      {argument && <span className="whitespace-pre-wrap break-words">{argument}</span>}
    </div>
  );
}

function ThinkingDots() {
  return (
    <span className="inline-flex gap-1" aria-label="Thinking">
      <span className="holo-dot w-1.5 h-1.5 rounded-full" />
      <span className="holo-dot w-1.5 h-1.5 rounded-full" />
      <span className="holo-dot w-1.5 h-1.5 rounded-full" />
    </span>
  );
}
