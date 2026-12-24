import { Bot, ChevronDown, ChevronUp, Hash, Loader2, MessageSquare, Send } from "lucide-react";
import { sendingLabel } from "./quickState";
import type { QuickPrompt } from "./useQuickPrompt";

const PILL = "inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-muted hover:bg-bg hover:text-text";

/** Under the prompt: the instance's name, the mode, the topic (agents), and send. */
export function QuickToolbar({ q, accent, mac }: { q: QuickPrompt; accent: string; mac: boolean }) {
  return (
    <div className="flex items-center gap-1 px-1.5 pb-2 pt-1">
      <InstancePicker q={q} mac={mac} />
      <ModePill q={q} accent={accent} />
      {q.mode === "agent" && <TopicPill q={q} />}
      <span className="flex-1" />
      {q.busy && (
        <span className="flex items-center gap-1.5 px-1 text-xs text-muted">
          <Loader2 size={14} className="animate-spin" />
          {sendingLabel(q.instance)}
        </span>
      )}
      <SendButton q={q} accent={accent} mac={mac} />
    </div>
  );
}

/** The instance's name: opens the instance menu. */
function InstancePicker({ q, mac }: { q: QuickPrompt; mac: boolean }) {
  const open = q.menu === "instance";
  return (
    <button
      type="button"
      className={`${PILL} ${open ? "bg-bg" : ""}`}
      onClick={() => q.toggleMenu("instance")}
      aria-expanded={open}
      aria-haspopup="listbox"
      aria-label={`Instance: ${q.instance?.label ?? "none"}${q.instance?.state === "stopped" ? " (stopped)" : ""}`}
      data-tooltip={`Instance (${mac ? "⌘" : "Ctrl+"}1-9)`}
    >
      <span className="font-medium text-text">{q.instance?.label}</span>
      {q.instance?.state === "stopped" && <span>· stopped</span>}
      {open ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
    </button>
  );
}

function ModePill({ q, accent }: { q: QuickPrompt; accent: string }) {
  const agent = q.mode === "agent";
  return (
    <button
      type="button"
      className={PILL}
      onClick={() => q.setMode(agent ? "chat" : "agent")}
      data-tooltip="Chat or agent (Tab)"
    >
      {agent ? <Bot size={14} style={{ color: accent }} /> : <MessageSquare size={14} />}
      <span className="font-medium text-text">{agent ? "Agent" : "Chat"}</span>
    </button>
  );
}

function TopicPill({ q }: { q: QuickPrompt }) {
  const running = !!q.context?.running;
  const topic = q.context?.topics.find((t) => t.id === q.topicId);
  return (
    <button
      type="button"
      className={`${PILL} ${q.menu === "topic" ? "bg-bg" : ""}`}
      onClick={() => q.toggleMenu("topic")}
      disabled={!running}
      data-tooltip={running ? "The topic it works in (optional)" : "Topics show once the instance runs"}
    >
      <Hash size={14} />
      <span className="max-w-[12rem] truncate">{topic?.title ?? "No topic"}</span>
      <ChevronDown size={12} />
    </button>
  );
}

function SendButton({ q, accent, mac }: { q: QuickPrompt; accent: string; mac: boolean }) {
  const ready = !!q.instance && !!q.text.trim() && !q.busy && !q.blocker;
  return (
    <button
      type="button"
      onClick={() => void q.send(true)}
      disabled={!ready}
      aria-label="Send"
      data-tooltip={`Send and open (Enter) · in the background (${mac ? "⌘" : "Ctrl+"}Enter)`}
      className="rounded-lg p-2 text-white hover:opacity-90 disabled:opacity-40"
      style={{ backgroundColor: accent }}
    >
      <Send size={17} />
    </button>
  );
}
