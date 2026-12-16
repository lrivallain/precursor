/**
 * Who wrote a conversation row, as its bubble shows it (#647): the icon in its
 * corner, the colour of its edge and an optional badge on the icon. The user
 * and the assistant have core's own; a plugin's message kind brings its own
 * (`registerMessageKind`), and can badge the assistant's replies to its rows.
 */

import type { ComponentType } from "react";
import { isPluginKind, messageKindSender, opensTurn, type MessageKindIconProps } from "./messageKinds";
import type { Message } from "./types";

type Icon = ComponentType<MessageKindIconProps>;
type KindRow = Pick<Message, "role" | "kind">;

/** Core's icon for an author, or a kind's own component. */
export type AuthorAvatar = "user" | "assistant" | Icon;
/** Core's colour for an author, or a kind's own CSS colour. */
export type AuthorTone = "user" | "assistant" | { color: string };

export interface RowAuthor {
  avatar: AuthorAvatar;
  tone: AuthorTone;
  badge?: Icon;
}

/** The badges `replyBadge` puts on the assistant's replies, by message id. */
export interface ReplyBadges {
  byId: ReadonlyMap<number, Icon>;
  /** The badge for the reply being written: it answers the latest turn. */
  pending?: Icon;
}

const COLOR_FUNCTION = /^(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([^;{}()]*\)$/i;
const HEX = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const CSS_VAR = /^var\(--[a-z0-9_-]+\)$/i;

/** Whether `value` is a CSS colour; outside a browser, a hex, a colour function or a variable. */
export function isCssColor(value: string): boolean {
  const v = value.trim();
  if (!v) return false;
  if (typeof CSS !== "undefined" && typeof CSS.supports === "function") {
    return CSS.supports("color", v) || CSS_VAR.test(v);
  }
  return HEX.test(v) || COLOR_FUNCTION.test(v) || CSS_VAR.test(v);
}

/**
 * The author a user or assistant row shows, or `undefined` for other rows
 * (system notices, tool calls, and the prompts core writes itself: wake-ups,
 * sub-session reports, step automation). `replyBadge` badges a plain
 * assistant reply; `replyBadges` says which ones get one.
 */
export function authorOf(
  m: KindRow,
  replyBadge?: Icon,
  isColor: (value: string) => boolean = isCssColor,
): RowAuthor | undefined {
  if (m.role !== "user" && m.role !== "assistant") return undefined;
  if (!writtenByAuthor(m.kind)) return undefined;
  const own = m.role;
  const sender = messageKindSender(m.kind);
  if (!sender) {
    const badge = own === "assistant" && !m.kind ? replyBadge : undefined;
    return badge ? { avatar: own, tone: own, badge } : { avatar: own, tone: own };
  }
  const avatar = avatarOf([sender.avatar, sender.icon], own);
  const tone: AuthorTone =
    typeof avatar === "string"
      ? avatar
      : sender.tone && isColor(sender.tone)
        ? { color: sender.tone.trim() }
        : own;
  return sender.badge ? { avatar, tone, badge: sender.badge } : { avatar, tone };
}

// Who wrote a row: a plain one and the user's own step request by their role, a
// plugin's by its kind; core's other kinds are prompts core wrote itself.
function writtenByAuthor(kind: string | null | undefined): boolean {
  return !kind || kind === "step_user_request" || isPluginKind(kind);
}

// A plugin bundle isn't type-checked against ours: take core's two names or a
// component, and skip anything else (a typo'd string would become an element).
function avatarOf(candidates: readonly unknown[], own: "user" | "assistant"): AuthorAvatar {
  for (const a of candidates) {
    if (a === "user" || a === "assistant") return a;
    if (typeof a === "function" || (typeof a === "object" && a !== null)) return a as Icon;
  }
  return own;
}

/**
 * Which assistant replies a kind's `replyBadge` reaches: the plain replies in
 * the turn a row of that kind opens, up to the next turn's prompt.
 */
export function replyBadges(messages: readonly (KindRow & Pick<Message, "id">)[]): ReplyBadges {
  const byId = new Map<number, Icon>();
  let current: Icon | undefined;
  for (const m of messages) {
    if (opensTurn(m)) current = messageKindSender(m.kind)?.replyBadge;
    else if (current && m.role === "assistant" && !m.kind) byId.set(m.id, current);
  }
  return { byId, pending: current };
}

/** The CSS colour of a tone: the accent for the user, `assistant` (the instance's) for the assistant. */
export function toneColor(tone: AuthorTone, assistant: string): string {
  if (tone === "user") return "var(--accent)";
  return tone === "assistant" ? assistant : tone.color;
}
