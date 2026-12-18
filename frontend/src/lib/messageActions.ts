/**
 * Icon buttons plugins add to a message's action bar (#682), next to the copy
 * buttons under a reply: which ones a message shows, and running one so that a
 * broken plugin can't break the transcript.
 *
 * Registered from a plugin's frontend bundle through `@precursor/host`; plugin
 * bundles load after the app has rendered, so the list is a store.
 */

import type { ComponentType } from "react";
import type { ConversationRef } from "./composerPlugins";
import { VersionedStore } from "./externalStore";
import type { OverlayHost } from "./plugins";
import type { MessageRole } from "./types";

/** The message an action is offered on. */
export interface ActionMessage {
  id: number;
  publicId: string;
  role: MessageRole;
  /** A plugin's message kind (`jarvis.voice`), or null for a plain turn. */
  kind: string | null;
  /** The raw markdown, as stored (the edited text when the user edited a reply). */
  content: string;
  /** The conversation the message belongs to. */
  conversation: ConversationRef;
}

export interface MessageAction {
  /** Unique across plugins: prefix it with the plugin's name. Registering it again replaces the earlier entry. */
  id: string;
  /** Tooltip (`data-tooltip`) and accessible name. */
  label: string;
  icon: ComponentType<{ size?: number; className?: string }>;
  /**
   * Runs on click or keyboard activation. The button ignores clicks until the
   * returned promise settles: for something that lasts (playing audio), start
   * it and return, so a second click reaches `run` again to stop it.
   */
  run: (message: ActionMessage, host: OverlayHost) => void | Promise<void>;
  /** Which messages show it; assistant replies only when omitted. */
  visible?: (message: ActionMessage) => boolean;
  /**
   * Whether it is at work on this message (reading it aloud): the button is
   * drawn pressed. Checked like `visible`.
   */
  active?: (message: ActionMessage) => boolean;
}

class MessageActionStore extends VersionedStore {
  private readonly actions = new Map<string, MessageAction>();
  private list: readonly MessageAction[] = [];

  register(action: MessageAction): () => void {
    this.actions.set(action.id, action);
    this.changed();
    return () => {
      if (this.actions.get(action.id) !== action) return;
      this.actions.delete(action.id);
      this.changed();
    };
  }

  /** In registration order (a replaced action keeps its place). */
  all(): readonly MessageAction[] {
    return this.list;
  }

  private changed(): void {
    this.list = [...this.actions.values()];
    this.notify();
  }
}

export const messageActionStore = new MessageActionStore();

/**
 * Add a button to the action bar of messages in every topic and chat. Call at
 * module scope from the plugin's entry; the returned function unregisters
 * (hot reload, tests).
 */
export function registerMessageAction(action: MessageAction): () => void {
  return messageActionStore.register(action);
}

/** The default `visible`: assistant replies. */
export function isReply(message: ActionMessage): boolean {
  return message.role === "assistant";
}

/**
 * The actions to show on `message`, in registration order. A `visible` that
 * throws hides its action, and so does a malformed entry (plugin bundles
 * aren't type-checked against the host); both are logged once.
 */
export function messageActionsFor(
  message: ActionMessage,
  actions: readonly MessageAction[],
): MessageAction[] {
  return actions.filter((action) => wellFormed(action) && isVisible(action, message));
}

// Transcripts re-render on every streamed token: say each problem once.
const reported = new WeakSet<object>();
// Stands for every entry that isn't an object (`null`, a string…).
const notAnObject = {};
function reportOnce(target: object, ...args: unknown[]): void {
  if (reported.has(target)) return;
  reported.add(target);
  console.error(...args);
}

function wellFormed(action: unknown): boolean {
  const ok =
    typeof action === "object" && action !== null
    && typeof (action as MessageAction).id === "string"
    && typeof (action as MessageAction).run === "function"
    && (action as MessageAction).icon != null;
  if (!ok) {
    reportOnce(typeof action === "object" && action !== null ? action : notAnObject, "Precursor: malformed message action; ignored", action);
  }
  return ok;
}

function isVisible(action: MessageAction, message: ActionMessage): boolean {
  if (!action.visible) return isReply(message);
  return ask(action, "whether it shows", () => action.visible?.(message));
}

/** Whether `action` says it is at work on `message`; a throw reads as no. */
export function isActive(action: MessageAction, message: ActionMessage): boolean {
  return action.active ? ask(action, "whether it is active", () => action.active?.(message)) : false;
}

function ask(action: MessageAction, what: string, question: () => boolean | undefined): boolean {
  try {
    return Boolean(question());
  } catch (err) {
    reportOnce(action, `Precursor: message action "${action.id}" failed to say ${what}`, err);
    return false;
  }
}

/** Run an action; a throw or a rejected promise is logged and goes no further. */
export async function runMessageAction(
  action: MessageAction,
  message: ActionMessage,
  host: OverlayHost,
): Promise<void> {
  try {
    await action.run(message, host);
  } catch (err) {
    console.error(`Precursor: message action "${action.id}" failed`, err);
  }
}
