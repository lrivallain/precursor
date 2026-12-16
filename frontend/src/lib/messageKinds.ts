/**
 * Message kinds (`Message.kind`) and the sender the chat view names for them.
 *
 * A row's kind marks who wrote it when its role alone doesn't say: a
 * step-by-step automation prompt, or a line a plugin stored (a voice
 * assistant's `jarvis.voice`). Registering a kind gives its rows a sender
 * label, with an icon, on user and assistant rows alike. Plugins register
 * theirs through `@precursor/host`; core registers its own below.
 */

import { useSyncExternalStore, type ComponentType } from "react";
import { Emitter } from "./externalStore";
import type { Message } from "./types";

export interface MessageKindIconProps {
  size?: number;
  className?: string;
}

export interface MessageKindSender {
  /** The sender's name, shown above the row (e.g. "Jarvis"). */
  label: string;
  /** Drawn before the label; a plugin passes its own logo. */
  icon?: ComponentType<MessageKindIconProps>;
  /**
   * The icon in the bubble's corner: the kind's own component, or `"user"` /
   * `"assistant"` to reuse core's icon and colour for that author. Defaults
   * to `icon`, else the row's role.
   */
  avatar?: ComponentType<MessageKindIconProps> | "user" | "assistant";
  /** The colour of the bubble's edge when `avatar` is the kind's own (any CSS colour). */
  tone?: string;
  /** A small badge at the avatar's bottom right: the channel the row came through. */
  badge?: ComponentType<MessageKindIconProps>;
  /** The badge on the assistant's replies to a row of this kind (the turn it opens). */
  replyBadge?: ComponentType<MessageKindIconProps>;
}

type KindRow = Pick<Message, "role" | "kind">;

// The kinds the backend lets a plugin store (`check_message_kind`).
const PLUGIN_KIND = /^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$/;
const PLUGIN_KIND_MAX = 32;

const kinds = new Map<string, MessageKindSender>();
const changes = new Emitter();

function setSender(kind: string, sender: MessageKindSender): void {
  kinds.set(kind, sender);
  changes.emit();
}

/**
 * Name the sender of rows of `kind`. A plugin's kinds are namespaced
 * (`<plugin>.<name>`, as the backend requires), so a plugin can't relabel
 * core's rows; registering a kind again replaces its sender.
 */
export function registerMessageKind(kind: string, sender: MessageKindSender): void {
  if (kind.length > PLUGIN_KIND_MAX || !PLUGIN_KIND.test(kind)) {
    console.warn(`Precursor: message kind "${kind}" ignored; a plugin's kinds look like "my-plugin.voice".`);
    return;
  }
  setSender(kind, sender);
}

export function messageKindSender(kind: string | null | undefined): MessageKindSender | undefined {
  return kind ? kinds.get(kind) : undefined;
}

/** A plugin's kinds hold a dot; core's (`compaction`, `wakeup`...) never do. */
export function isPluginKind(kind: string | null | undefined): boolean {
  return Boolean(kind?.includes("."));
}

/** A prompt that starts a turn (timeline, rewind); the backend's `opens_turn`. */
export function opensTurn(m: KindRow): boolean {
  if (m.role !== "user") return false;
  return !m.kind || m.kind === "step_automation" || m.kind === "step_user_request" || isPluginKind(m.kind);
}

/** The name the assistant's own turns get once a plugin speaks in the same chat. */
export const ASSISTANT_SENDER: MessageKindSender = { label: "Precursor" };

/** Whether a plugin wrote some of these rows: then both speakers are named. */
export function hasPluginRows(messages: readonly KindRow[]): boolean {
  return messages.some((m) => isPluginKind(m.kind));
}

/** The sender to name above a row, or `undefined` for its role's label. */
export function senderOf(m: KindRow, namedSpeakers = false): MessageKindSender | undefined {
  const registered = messageKindSender(m.kind);
  if (registered) return registered;
  return namedSpeakers && m.role === "assistant" && !m.kind ? ASSISTANT_SENDER : undefined;
}

/** Re-render when a kind is registered (a plugin bundle can load after the chat). */
export function useMessageKinds(): number {
  return useSyncExternalStore(changes.subscribe, changes.getVersion, changes.getVersion);
}

setSender("step_automation", { label: "Step-by-step automation" });
