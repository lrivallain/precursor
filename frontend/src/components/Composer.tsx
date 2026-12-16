import { useEffect, useRef, useState } from "react";
import {
  Loader2,
  Mic,
  Paperclip,
  Plus,
  RotateCcw,
  Send,
  Sparkles,
  Square,
  StopCircle,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { ATTACHMENT_ACCEPT } from "../lib/attachments";
import { useRefine } from "../lib/useRefine";
import { ComposerCompactProvider, useIsCompactWidth } from "../lib/composerCompact";
import type { SlashCommand } from "../lib/commands";
import type { Attachment } from "../lib/types";
import { insertAtCaret } from "../lib/caretInsert";
import { useReplyCycle } from "../lib/useReplyCycle";
import { SlashCommandPicker } from "./SlashCommandPicker";
import { AttachmentPreview } from "./AttachmentPreview";

export interface ComposerSpeech {
  supported: boolean;
  listening: boolean;
  error: string | null;
  toggle: () => void;
}

export interface ComposerAttachments {
  pending: Attachment[];
  uploadingCount: number;
  error: string | null;
  onFiles: (files: Iterable<File>) => void;
  onRemove: (id: number) => void;
}

interface Props {
  value: string;
  onChange: (next: string) => void;
  onSend: () => void;
  onStop: () => void;
  streaming: boolean;
  /** Let the user send while a turn streams: it goes to the running turn (topics and chats). */
  canSteer?: boolean;
  /** Slash-command suggestions for the autocomplete picker. */
  suggestions: SlashCommand[];
  /** Prior user messages, newest last — for ↑/↓ history recall. */
  userHistory: string[];
  speech: ComposerSpeech;
  /** Interim (in-progress) dictation transcript, shown while listening. */
  interimText: string;
  height: number;
  onResizeStart: (e: React.MouseEvent) => void;
  /** When provided, the composer supports attachments (paperclip / paste / drop). */
  attachments?: ComposerAttachments;
  placeholder?: string;
  /** Bump to focus the textarea (e.g. after an external prefill). */
  focusToken?: number;
  /** Focus the textarea once on mount (used by the "start" surfaces). */
  autoFocus?: boolean;
  /** Disable text entry (e.g. while an agent turn is in flight). The
   *  send/stop button is unaffected so a Stop control stays clickable. */
  disabled?: boolean;
  /** Optional controls rendered at the left of the bottom toolbar (e.g. the
   *  model + reasoning-effort pickers). Omitted for surfaces that don't use the
   *  global LLM model (e.g. SDK agent sessions). */
  toolbarStart?: React.ReactNode;
  /** Buttons rendered next to the microphone (the plugins' composer actions). */
  toolbarActions?: React.ReactNode;
  /** The model's suggested replies: Tab inserts them in an empty composer, Tab again cycles. */
  replies?: readonly string[];
}

const STEER_PLACEHOLDER = "Add to the running turn: the model reads it at its next step…";

const DEFAULT_PLACEHOLDER =
  "Type a message or /command… (Shift/Option+Enter for newline, ↑/↓ for history)";

/**
 * The single shared message composer used by both topics and chats: textarea
 * with slash-command autocomplete, ↑/↓ history recall, dictation, optional
 * attachments, a resize handle, and the send/stop button.
 */
export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  streaming,
  canSteer = false,
  suggestions,
  userHistory,
  speech,
  interimText,
  height,
  onResizeStart,
  attachments,
  placeholder,
  focusToken,
  autoFocus = false,
  disabled = false,
  toolbarStart,
  toolbarActions,
  replies,
}: Props) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const compact = useIsCompactWidth(toolbarRef);
  const btnPad = compact ? "p-1.5" : "p-2";
  const fileInputRef = useRef<HTMLInputElement>(null);
  const historyIndexRef = useRef<number | null>(null);
  const originalDraftRef = useRef<string>("");
  const [pickerIndex, setPickerIndex] = useState(0);
  const [isDraggingFile, setIsDraggingFile] = useState(false);

  const replyCycle = useReplyCycle(replies, value, onChange);
  const pickerOpen = suggestions.length > 0;
  useEffect(() => setPickerIndex(0), [value]);

  const {
    refine,
    revert,
    reset: resetRefine,
    canRevert,
    busy: refining,
    error: refineError,
  } = useRefine({ kind: "chat_message" });

  // Drop a stale revert once the draft is sent/cleared externally.
  useEffect(() => {
    if (!value) resetRefine();
  }, [value, resetRefine]);

  // Focus + move the caret to the end whenever an external prefill bumps the
  // token (e.g. the "Continue" button on an agent summary).
  useEffect(() => {
    if (!focusToken) return;
    const el = textareaRef.current;
    if (!el) return;
    el.focus();
    const end = el.value.length;
    el.setSelectionRange(end, end);
  }, [focusToken]);

  // Focus once on mount for "start" surfaces. preventScroll keeps the home
  // launcher from jumping to the composer when it mounts below the cards.
  useEffect(() => {
    if (!autoFocus) return;
    const el = textareaRef.current;
    if (!el) return;
    el.focus({ preventScroll: true });
    const end = el.value.length;
    el.setSelectionRange(end, end);
    // Mount-only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const hasPending = (attachments?.pending.length ?? 0) > 0;
  const sendDisabled = disabled || (!value.trim() && !hasPending);
  // A turn is running and what is typed now goes to it.
  const steering = streaming && canSteer;

  function triggerSend(): void {
    if (disabled) return;
    historyIndexRef.current = null;
    onSend();
  }

  function selectCommand(cmd: SlashCommand): void {
    onChange(`/${cmd.name} `);
    textareaRef.current?.focus();
  }

  return (
    <>
      {attachments &&
        (attachments.pending.length > 0 ||
          attachments.uploadingCount > 0 ||
          attachments.error) && (
          <div className="flex flex-wrap items-center gap-2">
            {attachments.pending.map((a) => (
              <AttachmentChip
                key={a.id}
                attachment={a}
                onRemove={() => attachments.onRemove(a.id)}
              />
            ))}
            {attachments.uploadingCount > 0 && (
              <span className="text-[11px] text-muted italic px-2 py-1">
                Uploading {attachments.uploadingCount}…
              </span>
            )}
            {attachments.error && (
              <span className="text-[11px] text-red-500 px-2 py-1">{attachments.error}</span>
            )}
          </div>
        )}
      {speech.error && (
        <div className="text-[11px] text-red-500 px-1">Dictation error: {speech.error}</div>
      )}
      <div
        className={`relative flex flex-col rounded-2xl border bg-surface transition-colors ${
          speech.listening
            ? "holo-active-rec border-transparent"
            : streaming
              ? "holo-active border-transparent"
              : isDraggingFile
                ? "border-accent ring-2 ring-accent/40"
                : "section-focus-border"
        }`}
        onDragOver={(e) => {
          if (attachments && e.dataTransfer.types.includes("Files")) {
            e.preventDefault();
            setIsDraggingFile(true);
          }
        }}
        onDragLeave={(e) => {
          if (attachments && !e.currentTarget.contains(e.relatedTarget as Node | null)) {
            setIsDraggingFile(false);
          }
        }}
        onDrop={(e) => {
          if (attachments && e.dataTransfer.types.includes("Files")) {
            e.preventDefault();
            setIsDraggingFile(false);
            attachments.onFiles(e.dataTransfer.files);
          }
        }}
      >
        <div
          role="separator"
          aria-orientation="horizontal"
          onMouseDown={onResizeStart}
          title="Drag to resize"
          className="absolute -top-2 left-0 right-0 h-2 cursor-row-resize group z-10"
        >
          <div className="h-px w-12 mx-auto mt-1 bg-border group-hover:bg-accent/60 transition-colors" />
        </div>
        {pickerOpen && (
          <SlashCommandPicker
            commands={suggestions}
            activeIndex={pickerIndex}
            onSelect={selectCommand}
            onHover={setPickerIndex}
          />
        )}
        {attachments && (
          <input
            ref={fileInputRef}
            type="file"
            accept={ATTACHMENT_ACCEPT}
            multiple
            className="hidden"
            onChange={(e) => {
              if (e.target.files) attachments.onFiles(e.target.files);
              e.target.value = "";
            }}
          />
        )}
        <div className="relative">
        <textarea
          ref={textareaRef}
          data-composer
          value={value}
          onChange={(e) => {
            historyIndexRef.current = null;
            if (canRevert) resetRefine();
            onChange(e.target.value);
          }}
          onPointerDown={replyCycle.onPointerDown}
          onPaste={(e) => {
            if (!attachments) return;
            const items = e.clipboardData?.items;
            if (!items) return;
            const files: File[] = [];
            for (const it of items) {
              if (it.kind === "file") {
                const f = it.getAsFile();
                if (f) files.push(f);
              }
            }
            if (files.length > 0) {
              e.preventDefault();
              attachments.onFiles(files);
            }
          }}
          onKeyDown={(e) => {
            if (pickerOpen) {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setPickerIndex((i) => (i + 1) % suggestions.length);
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setPickerIndex((i) => (i - 1 + suggestions.length) % suggestions.length);
                return;
              }
              if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && !e.altKey)) {
                e.preventDefault();
                selectCommand(suggestions[pickerIndex]);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                onChange("");
                return;
              }
            }
            if (replyCycle.onKeyDown(e)) return;
            if (e.key === "Escape" && streaming) {
              e.preventDefault();
              onStop();
              return;
            }
            if (e.key === "ArrowUp" && userHistory.length > 0) {
              const ta = e.currentTarget;
              const caretAtTop =
                historyIndexRef.current !== null ||
                !ta.value.slice(0, ta.selectionStart).includes("\n");
              if (caretAtTop) {
                e.preventDefault();
                if (historyIndexRef.current === null) {
                  originalDraftRef.current = value;
                  historyIndexRef.current = userHistory.length - 1;
                } else if (historyIndexRef.current > 0) {
                  historyIndexRef.current -= 1;
                }
                onChange(userHistory[historyIndexRef.current] ?? "");
                return;
              }
            }
            if (e.key === "ArrowDown" && historyIndexRef.current !== null) {
              const ta = e.currentTarget;
              const caretAtBottom = !ta.value.slice(ta.selectionStart).includes("\n");
              if (caretAtBottom) {
                e.preventDefault();
                const next = historyIndexRef.current + 1;
                if (next >= userHistory.length) {
                  historyIndexRef.current = null;
                  onChange(originalDraftRef.current);
                } else {
                  historyIndexRef.current = next;
                  onChange(userHistory[next]);
                }
                return;
              }
            }
            if (e.key === "Enter") {
              if (e.altKey) {
                // Option/Alt+Enter inserts a newline at the caret.
                e.preventDefault();
                insertAtCaret(e.currentTarget, "\n", onChange);
                historyIndexRef.current = null;
                return;
              }
              if (!e.shiftKey) {
                e.preventDefault();
                triggerSend();
              }
              // Shift+Enter falls through to a default textarea newline.
            }
          }}
          placeholder={
            speech.listening && interimText
              ? ""
              : steering
                ? STEER_PLACEHOLDER
                : (replyCycle.placeholder ?? placeholder ?? DEFAULT_PLACEHOLDER)
          }
          style={{ height }}
          disabled={disabled}
          className="w-full resize-none bg-transparent px-3 pt-3 pb-1 text-sm outline-none disabled:opacity-50 disabled:cursor-not-allowed placeholder:text-muted"
        />
        {speech.listening && interimText && (
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words px-3 pt-3 pb-1 text-sm"
          >
            <span className="invisible">{value}</span>
            <span className="italic text-muted">
              {(value && !/\s$/.test(value) ? " " : "") + interimText}
            </span>
          </div>
        )}
        </div>
        <div ref={toolbarRef} className="flex flex-wrap items-center gap-x-2 gap-y-1 px-2 pb-2 pt-1">
          <div className="flex flex-wrap items-center gap-1 min-w-0 flex-1">
            {attachments && (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className={`${btnPad} rounded-lg text-muted hover:text-text hover:bg-bg`}
                aria-label="Attach file"
                data-tooltip="Attach file (image, pdf, docx, pptx, or text/code)"
              >
                <Plus size={18} />
              </button>
            )}
            <ComposerCompactProvider value={compact}>{toolbarStart}</ComposerCompactProvider>
          </div>
          <div className="flex items-center gap-1 shrink-0 ml-auto">
            <button
              type="button"
              onClick={async () => {
                if (canRevert) {
                  const prev = revert();
                  if (prev !== null) onChange(prev);
                  return;
                }
                const next = await refine(value);
                if (next !== null) onChange(next);
              }}
              disabled={refining || (!canRevert && !value.trim())}
              className={`${btnPad} rounded-lg disabled:opacity-40 ${
                refineError
                  ? "text-red-500 hover:bg-bg"
                  : "text-muted hover:text-text hover:bg-bg"
              }`}
              aria-label={canRevert ? "Restore your original text" : "Refine with AI"}
              data-tooltip={
                refineError ??
                (canRevert ? "Restore your original text" : "Refine with AI")
              }
            >
              {refining ? (
                <Loader2 size={18} className="animate-spin" />
              ) : canRevert ? (
                <RotateCcw size={18} />
              ) : (
                <Sparkles size={18} />
              )}
            </button>
            <ComposerCompactProvider value={compact}>{toolbarActions}</ComposerCompactProvider>
            {speech.supported && speech.listening && (
              <span className="flex items-center gap-1.5 pl-1 pr-1.5 text-[11px] text-red-500">
                <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-red-500 animate-pulse" />
                Listening…
              </span>
            )}
            {speech.supported && (
              <button
                type="button"
                onClick={speech.toggle}
                className={`${btnPad} rounded-lg ${
                  speech.listening
                    ? "bg-red-600 text-white animate-pulse"
                    : "text-muted hover:text-text hover:bg-bg"
                }`}
                aria-label={speech.listening ? "Stop dictation" : "Dictate"}
                aria-pressed={speech.listening}
                data-tooltip={speech.listening ? "Stop dictation" : "Dictate (Azure Speech)"}
              >
                {speech.listening ? (
                  <Square size={18} />
                ) : (
                  <Mic size={18} />
                )}
              </button>
            )}
            {streaming && (
              <button
                onClick={onStop}
                className={`${btnPad} rounded-lg text-muted hover:text-text hover:bg-bg`}
                aria-label="Stop generation"
                data-tooltip="Stop generation"
              >
                <StopCircle size={18} />
              </button>
            )}
            {(!streaming || (steering && value.trim())) && (
              <button
                onClick={triggerSend}
                disabled={sendDisabled}
                className={`${btnPad} rounded-lg bg-accent text-white disabled:opacity-40 disabled:hover:bg-accent hover:bg-accent/90`}
                aria-label={steering ? "Send to the running turn" : "Send"}
                data-tooltip={steering ? "Send to the running turn (Enter)" : "Send (Enter)"}
              >
                <Send size={18} />
              </button>
            )}
          </div>
        </div>
      </div>
    </>
  );
}

function AttachmentChip({
  attachment,
  onRemove,
}: {
  attachment: Attachment;
  onRemove: () => void;
}) {
  const label = attachment.original_filename || `attachment-${attachment.id}`;
  const isImage = attachment.mime.startsWith("image/");
  return (
    <div className="flex items-center gap-2 pl-1 pr-2 py-1 rounded border border-border bg-surface text-xs max-w-[14rem]">
      <AttachmentPreview
        attachment={attachment}
        url={api.attachments.url(attachment.id)}
        className="w-8 h-8 rounded border border-border shrink-0 flex items-center justify-center text-muted hover:text-text"
      >
        {isImage ? (
          <img
            src={api.attachments.url(attachment.id)}
            alt=""
            className="w-8 h-8 rounded object-cover border border-border shrink-0"
          />
        ) : (
          <Paperclip size={14} />
        )}
      </AttachmentPreview>
      <span className="truncate" data-tooltip={label}>
        {label}
      </span>
      <button
        type="button"
        onClick={onRemove}
        className="p-0.5 rounded text-muted hover:text-text hover:bg-bg shrink-0"
        aria-label={`Remove ${label}`}
        data-tooltip="Remove"
      >
        <X size={12} />
      </button>
    </div>
  );
}
