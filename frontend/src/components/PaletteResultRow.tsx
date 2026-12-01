import type { ComponentType, MouseEvent, ReactNode } from "react";
import {
  AlignLeft,
  AudioLines,
  Bot,
  Lightbulb,
  MessageSquare,
  MessagesSquare,
  NotebookText,
  Paperclip,
  Radio,
  Sparkles,
  StickyNote,
  Type,
  User,
} from "lucide-react";
import type { IQNavHit } from "../lib/iq";
import { sectionColor } from "../lib/sections";
import type { IQField, SearchSection } from "../lib/types";
import { wantsNewTab } from "./tabs/openInNewTab";

// Section → icon for a content hit's left badge (tinted via sectionColor).
const SECTION_ICON: Record<SearchSection, ComponentType<{ size?: number; className?: string }>> = {
  topics: MessagesSquare,
  chats: MessageSquare,
  live: Radio,
  agents: Bot,
};

// Which field matched → badge label + icon. Title hits are grouped separately;
// the icon still disambiguates the origin of a hit at a glance.
const FIELD_META: Record<
  IQField,
  { label: string; icon: ComponentType<{ size?: number; className?: string }> }
> = {
  title: { label: "Title", icon: Type },
  description: { label: "Description", icon: AlignLeft },
  message: { label: "Message", icon: MessageSquare },
  prompt: { label: "Prompt", icon: User },
  answer: { label: "Answer", icon: Sparkles },
  transcript: { label: "Transcript", icon: AudioLines },
  insight: { label: "Insight", icon: Lightbulb },
  notes: { label: "Notes", icon: StickyNote },
  summary: { label: "Summary", icon: Sparkles },
  brief: { label: "Brief", icon: NotebookText },
  attachment: { label: "Attachment", icon: Paperclip },
  memory: { label: "Memory", icon: StickyNote },
};

// Words worth highlighting: the query's terms, not the whole phrase, since IQ
// matches them independently and in any order.
function queryTerms(query: string): string[] {
  return Array.from(
    new Set(
      query
        .toLowerCase()
        .split(/[^\p{L}\p{N}_]+/u)
        .filter((w) => w.length >= 2),
    ),
  ).sort((a, b) => b.length - a.length);
}

// Human labels for the section chip on a content hit.
const SECTION_LABEL: Record<SearchSection, string> = {
  topics: "Topic",
  chats: "Chat",
  live: "Live",
  agents: "Agent",
};

/**
 * Split `text` around every (case-insensitive) occurrence of `query`, wrapping
 * matches in a tinted <mark> so the palette shows *where* a hit matched. `cls`
 * carries the section's colour so the highlight reads in that section's hue.
 */
function highlight(text: string, query: string, cls: string): ReactNode {
  const terms = queryTerms(query);
  if (!terms.length) return text;
  const lower = text.toLowerCase();
  const out: ReactNode[] = [];
  let i = 0;
  let key = 0;
  for (;;) {
    let idx = -1;
    let len = 0;
    for (const t of terms) {
      const at = lower.indexOf(t, i);
      if (at >= 0 && (idx < 0 || at < idx)) {
        idx = at;
        len = t.length;
      }
    }
    if (idx < 0) {
      out.push(text.slice(i));
      break;
    }
    if (idx > i) out.push(text.slice(i, idx));
    out.push(
      <mark key={key++} className={`rounded-[3px] px-0.5 ${cls}`}>
        {text.slice(idx, idx + len)}
      </mark>,
    );
    i = idx + len;
  }
  return out;
}

interface Props {
  hit: IQNavHit;
  /** The row's place in the palette's flat activation order. */
  index: number;
  /** The source number, for an answer's sources. */
  citation?: number;
  active: boolean;
  query: string;
  onHover: () => void;
  onRun: () => void;
  /** ⌘/Ctrl-click or middle click: open the hit in a background tab. */
  onRunInTab?: () => void;
}

/** A content hit in the command palette: section badge, highlighted title or snippet, matched field. */
export function PaletteResultRow({ hit: r, index, citation, active: isActive, query, onHover, onRun, onRunInTab }: Props) {
  const tint = sectionColor(r.section).icon;
  const accent = sectionColor(r.section).accentText;
  const SectionIcon = SECTION_ICON[r.section];
  const meta = FIELD_META[r.field];
  const FieldIcon = meta.icon;
  const onClick = (e: MouseEvent) => {
    if (onRunInTab && wantsNewTab(e)) {
      e.preventDefault();
      onRunInTab();
    } else if (e.button === 0) {
      onRun();
    }
  };
  // Title hits show the (highlighted) title as the primary line; body hits
  // show the title plainly with the highlighted snippet beneath it.
  return (
    <li>
      <button
        type="button"
        data-row={index}
        onMouseMove={onHover}
        onClick={onClick}
        onAuxClick={onClick}
        // A middle press would otherwise start the browser's autoscroll.
        onMouseDown={(e) => {
          if (e.button === 1 && onRunInTab) e.preventDefault();
        }}
        className={`flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left ${
          isActive ? "bg-surface" : "hover:bg-surface/60"
        }`}
      >
        <span
          className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${tint}`}
        >
          {citation !== undefined ? (
            <span className="text-xs font-semibold">{citation}</span>
          ) : (
            <SectionIcon size={16} />
          )}
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="flex items-center gap-1.5">
            <span className="truncate text-sm font-medium">
              {r.is_title ? highlight(r.title, query, tint) : r.title}
            </span>
            <span
              className={`shrink-0 text-[10px] font-medium uppercase tracking-wide ${accent}`}
            >
              {SECTION_LABEL[r.section]}
            </span>
          </span>
          {!r.is_title && r.snippet && r.snippet !== r.title && (
            <span className="truncate text-[11px] text-muted">
              {r.role && (
                <span className="mr-1 font-medium capitalize text-muted/80">
                  {r.role}:
                </span>
              )}
              {highlight(r.snippet, query, tint)}
            </span>
          )}
        </span>
        <span
          className={`ml-auto flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-medium ${tint}`}
          data-tooltip={`Matched in ${meta.label.toLowerCase()}`}
        >
          <FieldIcon size={11} />
          {meta.label}
        </span>
      </button>
    </li>
  );
}
