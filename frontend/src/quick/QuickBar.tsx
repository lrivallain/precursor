import { ChevronDown, ChevronUp } from "lucide-react";
import { useLayoutEffect, type CSSProperties } from "react";
import { InstanceLogo } from "../manager/InstanceLogo";
import { InstanceMenu, TopicMenu } from "./QuickMenus";
import { QuickToolbar } from "./QuickToolbar";
import { accentOf, placeholder } from "./quickState";
import type { QuickPrompt } from "./useQuickPrompt";

const MAX_LINES_PX = 200;

/** The bar: the instance's logo (its picker), the prompt, then mode, topic and send. */
export function QuickBar({ q, mac }: { q: QuickPrompt; mac: boolean }) {
  const accent = accentOf(q.instance);
  return (
    <div style={{ "--quick-accent": accent } as CSSProperties}>
      <div className="flex rounded-2xl border border-[var(--quick-accent)] bg-surface">
        <InstanceButton q={q} mac={mac} />
        <div className="min-w-0 flex-1">
          <PromptInput q={q} accent={accent} />
          <QuickToolbar q={q} accent={accent} mac={mac} />
        </div>
      </div>
      {q.menu === "instance" && (
        <InstanceMenu instances={q.instances} current={q.instance?.name ?? null} mac={mac} onChoose={q.choose} />
      )}
      {q.menu === "topic" && q.context && (
        <TopicMenu topics={q.context.topics} current={q.topicId} onChoose={q.pickTopic} onClose={q.closeMenu} />
      )}
    </div>
  );
}

/** The instance's tinted logo, which opens the instance menu. */
function InstanceButton({ q, mac }: { q: QuickPrompt; mac: boolean }) {
  const open = q.menu === "instance";
  return (
    <button
      type="button"
      onClick={() => q.toggleMenu("instance")}
      aria-label={`Instance: ${q.instance?.name ?? "none"}`}
      aria-expanded={open}
      data-tooltip={`Instance (${mac ? "⌘" : "Ctrl+"}1-9)`}
      className={`m-2 mr-0 flex h-11 w-10 shrink-0 flex-col items-center justify-center gap-0.5 self-start rounded-lg text-muted hover:bg-bg ${open ? "bg-bg" : ""}`}
    >
      {q.instance && (
        <span className={q.instance.state === "running" ? "" : "opacity-50"}>
          <InstanceLogo row={q.instance} size={26} />
        </span>
      )}
      {open ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
    </button>
  );
}

/** The prompt, growing with its text up to a few lines. */
function PromptInput({ q, accent }: { q: QuickPrompt; accent: string }) {
  const { input, text } = q;
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_LINES_PX)}px`;
  }, [text, input]);
  return (
    <textarea
      ref={input}
      rows={1}
      autoFocus
      value={text}
      onChange={(e) => q.setText(e.target.value)}
      onKeyDown={q.onKeyDown}
      // Read-only, not disabled, while sending: it keeps the focus, so Esc
      // still closes the bar and typing resumes after a failure.
      readOnly={q.busy}
      placeholder={placeholder(q.mode, q.instance)}
      aria-label="Prompt"
      style={{ caretColor: accent }}
      className="block w-full resize-none bg-transparent px-2.5 pb-1 pt-4 text-[15px] outline-none placeholder:text-muted read-only:opacity-60"
    />
  );
}
