import { useLayoutEffect, type CSSProperties } from "react";
import { InstanceLogo } from "../manager/InstanceLogo";
import { InstanceMenu, TopicMenu } from "./QuickMenus";
import { QuickToolbar } from "./QuickToolbar";
import { accentOf, placeholder } from "./quickState";
import type { QuickPrompt } from "./useQuickPrompt";

const MIN_PX = 92; // three lines
const MAX_PX = 320; // about twelve, then it scrolls
// With a menu open below it: the bar stays within the space under it on a
// small screen (the window can't be moved, and only grows downwards).
const MENU_MAX_PX = 120;

/** The bar: the instance's logo, the prompt, then the instance, mode, topic and send. */
export function QuickBar({ q, mac }: { q: QuickPrompt; mac: boolean }) {
  const accent = accentOf(q.instance);
  return (
    <div style={{ "--quick-accent": accent } as CSSProperties}>
      <div className="flex rounded-2xl border border-[var(--quick-accent)] bg-surface">
        <InstanceMark q={q} />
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

/** The instance's tinted logo: where the prompt goes (picked below the prompt). */
function InstanceMark({ q }: { q: QuickPrompt }) {
  // Its slot is kept while the instances load, so the prompt doesn't move.
  const dim = q.instance && q.instance.state !== "running" ? "opacity-50" : "";
  return (
    <span className={`ml-3 mt-3.5 size-7 shrink-0 self-start ${dim}`}>
      {q.instance && <InstanceLogo row={q.instance} size={28} />}
    </span>
  );
}

/** The prompt: a few lines from the start, growing with its text, then scrolling. */
function PromptInput({ q, accent }: { q: QuickPrompt; accent: string }) {
  const { input, text } = q;
  const max = q.menu ? MENU_MAX_PX : MAX_PX;
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(Math.max(el.scrollHeight, MIN_PX), max)}px`;
  }, [text, input, max]);
  return (
    <textarea
      ref={input}
      rows={3}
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
      className="block w-full resize-none bg-transparent px-3 pb-1 pt-4 text-[15px] leading-6 outline-none placeholder:text-muted read-only:opacity-60"
    />
  );
}
