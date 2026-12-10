import { VersionedStore, useStoreVersion } from "./externalStore";
import { mcpAuthStore } from "./mcpAuth";
import { resumeConversation, streamChat, streamChatSession, type ChatStreamBody } from "./sse";
import {
  joinUnsent,
  postSteer,
  SteerSender,
  withoutEchoed,
  type QueuedSteer,
} from "./steering";
import { parseToolMeta, STOPPED_TOOL_RESULT } from "./toolMeta";
import type { Attachment, Message, ToolApproval, WorkspaceTurnContext } from "./types";

export interface UsageReport {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

// A conversation is either a topic or a flat chat session. The store keys
// everything by a `kind:id` string so topic 5 and chat 5 never collide.
export type ConvKind = "topic" | "chat";

export function convKey(kind: ConvKind, id: number): string {
  return `${kind}:${id}`;
}

function parseKey(key: string): { kind: ConvKind; id: number } {
  const idx = key.indexOf(":");
  return { kind: key.slice(0, idx) as ConvKind, id: Number(key.slice(idx + 1)) };
}

// FK fields to stamp on buffered messages so they round-trip like persisted ones.
export function containerFields(
  kind: ConvKind,
  id: number,
): { topic_id: number | null; chat_id: number | null } {
  return kind === "topic" ? { topic_id: id, chat_id: null } : { topic_id: null, chat_id: id };
}

interface Session {
  key: string;
  kind: ConvKind;
  id: number;
  streaming: boolean;
  pendingContent: string;
  // The model's thinking for the in-progress round, attached to the assistant
  // message that round persists (`tool_calls` or `done`).
  pendingReasoning: string;
  messages: Message[];
  abort: AbortController;
  // Usage reported for the in-progress round, applied to the next assistant
  // message persisted by `tool_calls` or `done`.
  pendingUsage: UsageReport | null;
  // Usage of the most recent completed round.
  lastUsage: UsageReport | null;
  requestError: string | null;
  // Messages sent while the turn runs, until the turn takes them (see steer()).
  queued: QueuedSteer[];
  // Sends the queue to the server, in order, for the current request.
  sender: SteerSender;
  // The turn reported an error: what it never read goes back to the composer
  // rather than out as a new prompt.
  turnFailed: boolean;
  // Sent with the request again when a late message goes out as the next turn.
  workspaceContext?: WorkspaceTurnContext;
  // What the turn never took because it stopped, failed or parked on approvals,
  // for the composer to give back (takeUnsent).
  unsent: string;
  unsentAttachments: Attachment[];
  // A prompt (a late message sent as the next turn too) until the server takes
  // it: if refused, it goes back to the composer with its attachments.
  fallback: string;
  fallbackAttachments: Attachment[];
}

// A new prompt, given back if the server refuses it before storing it.
interface Fallback {
  text: string;
  attachments: Attachment[];
}

const EMPTY_APPROVALS: ToolApproval[] = [];
const EMPTY_QUEUE: QueuedSteer[] = [];

// Move what the turn never read (its queue, a fallback prompt not yet echoed)
// to `unsent`, for the composer to take back.
function collectUnsent(session: Session): void {
  const parts = [session.unsent, session.fallback, joinUnsent(session.queued)];
  session.unsent = parts.filter(Boolean).join("\n\n");
  session.unsentAttachments = [...session.unsentAttachments, ...session.fallbackAttachments];
  dropFallback(session);
  session.queued = [];
}

// The server stored the prompt: nothing to give back if the turn fails now.
function dropFallback(session: Session): void {
  session.fallback = "";
  session.fallbackAttachments = [];
}

function newSession(
  key: string,
  initial: Message[],
  abort: AbortController,
  workspaceContext: WorkspaceTurnContext | undefined,
  fallback: Fallback | undefined,
): Session {
  const { kind, id } = parseKey(key);
  return {
    key,
    kind,
    id,
    streaming: true,
    pendingContent: "",
    pendingReasoning: "",
    messages: initial,
    abort,
    pendingUsage: null,
    lastUsage: null,
    requestError: null,
    queued: [],
    sender: steerSender(kind, id),
    turnFailed: false,
    workspaceContext,
    unsent: "",
    unsentAttachments: [],
    fallback: fallback?.text ?? "",
    fallbackAttachments: fallback?.attachments ?? [],
  };
}

function steerSender(kind: ConvKind, id: number): SteerSender {
  return new SteerSender((turnId, content) => postSteer(kind, id, turnId, content));
}

type DriveCall = (opts: {
  signal: AbortSignal;
  onEvent: (ev: { event: string; data: string }) => void;
}) => Promise<void>;

// The prompt shown until the server's `user_message` echo gives it its real id.
function optimisticPrompt(
  kind: ConvKind,
  id: number,
  content: string,
  attachments?: Attachment[],
): Message {
  return {
    id: -Date.now(),
    ...containerFields(kind, id),
    role: "user",
    content,
    tool_calls: null,
    created_at: new Date().toISOString(),
    attachments: attachments && attachments.length ? attachments : [],
  };
}

function hashString(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return h;
}

class StreamStore extends VersionedStore {
  private sessions = new Map<string, Session>();
  private remoteStreaming = new Set<string>();
  // Open approvals per conversation. Kept apart from `sessions`: they outlive a
  // finished stream (the turn is parked on them) and are reloaded from the server.
  private approvalMap = new Map<string, ToolApproval[]>();
  private onCompleteCb: ((key: string, ok: boolean) => void) | null = null;

  setOnComplete(cb: ((key: string, ok: boolean) => void) | null): void {
    this.onCompleteCb = cb;
  }

  hasSession(key: string): boolean {
    return this.sessions.has(key);
  }

  isStreaming(key: string): boolean {
    return (
      (this.sessions.get(key)?.streaming ?? false) || this.remoteStreaming.has(key)
    );
  }

  pendingContent(key: string): string {
    return this.sessions.get(key)?.pendingContent ?? "";
  }

  pendingReasoning(key: string): string {
    return this.sessions.get(key)?.pendingReasoning ?? "";
  }

  bufferedMessages(key: string): Message[] {
    return this.sessions.get(key)?.messages ?? [];
  }

  lastUsage(key: string): UsageReport | null {
    return this.sessions.get(key)?.lastUsage ?? null;
  }

  requestError(key: string): string | null {
    return this.sessions.get(key)?.requestError ?? null;
  }

  queued(key: string): QueuedSteer[] {
    return this.sessions.get(key)?.queued ?? EMPTY_QUEUE;
  }

  /**
   * Send a message to the turn streaming in this window; the model gets it at
   * its next round. False when no turn streams here: send it as a new turn.
   */
  steer(key: string, content: string): boolean {
    const session = this.sessions.get(key);
    if (!session?.streaming) return false;
    const item: QueuedSteer = { content, steerId: null };
    session.queued = [...session.queued, item];
    // A refused message stays queued: the turn has ended, so it goes out as
    // the next turn (see followUp()).
    session.sender.send(item);
    this.notify();
    return true;
  }

  /** The messages the last turn never took, cleared once read. */
  takeUnsent(key: string): string {
    const session = this.sessions.get(key);
    if (!session?.unsent) return "";
    const text = session.unsent;
    session.unsent = "";
    return text;
  }

  /** The attachments of a prompt the server refused, cleared once read. */
  takeUnsentAttachments(key: string): Attachment[] {
    const session = this.sessions.get(key);
    if (!session?.unsentAttachments.length) return [];
    const attachments = session.unsentAttachments;
    session.unsentAttachments = [];
    return attachments;
  }

  /** Streaming conversation ids of a given kind (local + remote). */
  streamingIds(kind: ConvKind): number[] {
    const out = new Set<number>();
    for (const s of this.sessions.values()) {
      if (s.streaming && s.kind === kind) out.add(s.id);
    }
    for (const key of this.remoteStreaming) {
      const { kind: k, id } = parseKey(key);
      if (k === kind) out.add(id);
    }
    return [...out];
  }

  setRemoteStreaming(key: string, value: boolean): void {
    const has = this.remoteStreaming.has(key);
    if (value && !has) {
      this.remoteStreaming.add(key);
      this.notify();
    } else if (!value && has) {
      this.remoteStreaming.delete(key);
      this.notify();
    }
  }

  approvals(key: string): ToolApproval[] {
    return this.approvalMap.get(key) ?? EMPTY_APPROVALS;
  }

  setApprovals(key: string, rows: ToolApproval[]): void {
    if (rows.length === 0 && !this.approvalMap.has(key)) return;
    if (rows.length === 0) this.approvalMap.delete(key);
    else this.approvalMap.set(key, rows);
    this.notify();
  }

  clear(key: string): void {
    if (this.sessions.delete(key)) this.notify();
  }

  /**
   * Abort a stream. Tool calls still running settle as stopped right away
   * instead of spinning until a reload replaces the buffer; their ids are
   * returned so the caller can record them server-side.
   */
  stop(key: string): string[] {
    const session = this.sessions.get(key);
    if (!session) return [];
    const stopped: string[] = [];
    session.messages = session.messages.map((m) => {
      if (m.role !== "tool") return m;
      const meta = parseToolMeta(m.tool_calls);
      if (!meta?.pending) return m;
      if (meta.tool_call_id) stopped.push(meta.tool_call_id);
      return {
        ...m,
        content: STOPPED_TOOL_RESULT,
        tool_calls: JSON.stringify({ ...meta, pending: false, stopped: true }),
      };
    });
    // Set aside what the turn never read now: the caller clears the session
    // once the stopped turn is saved, maybe before the request settles.
    void session.sender.settled();
    collectUnsent(session);
    session.abort.abort();
    this.notify();
    return stopped;
  }

  async start(
    key: string,
    content: string,
    promptOverride?: string,
    attachments?: Attachment[],
    noteAttachmentIds?: number[],
    workspaceContext?: WorkspaceTurnContext,
  ): Promise<void> {
    return this.run(
      key,
      {
        content,
        ...(workspaceContext ? { workspace_context: workspaceContext } : {}),
        ...(promptOverride ? { prompt_override: promptOverride } : {}),
        ...(attachments && attachments.length
          ? { attachment_ids: attachments.map((a) => a.id) }
          : {}),
        ...(noteAttachmentIds && noteAttachmentIds.length
          ? { note_attachment_ids: noteAttachmentIds }
          : {}),
      },
      content,
      attachments,
    );
  }

  /**
   * Replay a persisted user turn whose answer failed. The backend reuses that
   * message (attachments included) and deletes everything recorded after it, so
   * the optimistic bubble reconciles onto the same id and the transcript keeps
   * a single copy of the prompt.
   */
  async retry(
    key: string,
    messageId: number,
    content: string,
    attachments?: Attachment[],
    workspaceContext?: WorkspaceTurnContext,
  ): Promise<void> {
    return this.run(
      key,
      {
        content,
        retry_message_id: messageId,
        ...(workspaceContext ? { workspace_context: workspaceContext } : {}),
      },
      content,
      attachments,
    );
  }

  private async run(
    key: string,
    body: ChatStreamBody,
    content: string,
    attachments?: Attachment[],
  ): Promise<void> {
    const { kind, id } = parseKey(key);
    const optimistic = optimisticPrompt(kind, id, content, attachments);
    return this.drive(
      key,
      [optimistic],
      (opts) => (kind === "topic" ? streamChat(id, body, opts) : streamChatSession(id, body, opts)),
      {
        workspaceContext: body.workspace_context ?? undefined,
        // A new prompt the server refuses (another turn holds the conversation)
        // goes back to the composer; a retried one is already stored.
        fallback:
          body.retry_message_id == null ? { text: content, attachments: attachments ?? [] } : undefined,
      },
    );
  }

  /**
   * Continue a turn that parked on tool approvals. The server runs the approved
   * tools, records every result, then lets the model carry on (it may park again).
   */
  async resume(key: string): Promise<void> {
    const { kind, id } = parseKey(key);
    return this.drive(key, [], (opts) => resumeConversation(kind, id, opts), {
      quietConflict: true,
    });
  }

  private async drive(
    key: string,
    initial: Message[],
    call: DriveCall,
    {
      quietConflict = false,
      workspaceContext,
      fallback,
    }: { quietConflict?: boolean; workspaceContext?: WorkspaceTurnContext; fallback?: Fallback } = {},
  ): Promise<void> {
    if (this.sessions.get(key)?.streaming) return;
    const controller = new AbortController();
    const session = newSession(key, initial, controller, workspaceContext, fallback);
    this.sessions.set(key, session);
    this.notify();

    // False when the user stopped the turn or the request failed.
    let ok = true;
    try {
      let request = call;
      for (;;) {
        await request({
          signal: controller.signal,
          onEvent: (ev) => this.handleEvent(key, ev),
        });
        const followUp = await this.followUp(session);
        if (!followUp) break;
        request = followUp;
      }
    } catch (err) {
      ok = false;
      // Another window already resumed this turn: nothing to report.
      const conflict = quietConflict && (err as { status?: number }).status === 409;
      // A stopped turn's session may already be replaced by a newer turn's.
      const current = this.sessions.get(key) === session;
      if ((err as Error).name !== "AbortError" && !conflict && current) {
        console.error(err);
        const message = err instanceof Error ? err.message : String(err);
        session.requestError = message;
        this.handleEvent(key, {
          event: "error",
          data: JSON.stringify({ message }),
        });
      }
    } finally {
      // Settle this turn's own session only: once Stop has cleared it, the
      // key may hold a newer turn that is still running.
      session.streaming = false;
      void session.sender.settled();
      collectUnsent(session);
      if (this.sessions.get(key) === session) this.notify();
      this.onCompleteCb?.(key, ok);
    }
  }

  /**
   * A message sent too late for the turn that just ended (the server refused
   * it) goes out as the next turn, in the same stream. Not when the turn parked
   * on approvals: a new prompt would abandon them.
   */
  private async followUp(session: Session): Promise<DriveCall | null> {
    await session.sender.settled();
    session.sender = steerSender(session.kind, session.id);
    const content = joinUnsent(session.queued);
    if (!content || session.turnFailed || session.abort.signal.aborted) return null;
    if (this.approvals(session.key).length > 0) return null;
    session.queued = [];
    session.fallback = content;
    const { kind, id, workspaceContext } = session;
    const body = { content, ...(workspaceContext ? { workspace_context: workspaceContext } : {}) };
    session.messages = [...session.messages, optimisticPrompt(kind, id, content)];
    this.notify();
    return (opts) =>
      kind === "topic" ? streamChat(id, body, opts) : streamChatSession(id, body, opts);
  }

  private handleEvent(key: string, ev: { event: string; data: string }): void {
    const session = this.sessions.get(key);
    if (!session) return;
    const fk = containerFields(session.kind, session.id);
    const payload = JSON.parse(ev.data) as Record<string, unknown>;
    const now = new Date().toISOString();

    if (ev.event === "turn") {
      // The turn runs server-side under this id, its steering queue open; the
      // prompt that started it is stored.
      session.sender.start(payload.turn_id as string);
      dropFallback(session);
      return;
    }
    if (ev.event === "user_message") {
      // A message sent mid-turn, now handed to the model: no longer queued.
      if (typeof payload.steer_id === "string") {
        session.queued = withoutEchoed(session.queued, payload.steer_id, payload.content as string);
      } else {
        dropFallback(session);
      }
      // Reconcile the optimistic user message inserted by start() — keep the
      // displayed content stable, just upgrade the id to the persisted one.
      const realId = payload.id as number;
      const realContent = payload.content as string;
      const realAttachments =
        (payload.attachments as Attachment[] | undefined) ?? [];
      const idx = session.messages.findIndex(
        (m) => m.role === "user" && m.id < 0,
      );
      if (idx >= 0) {
        session.messages[idx] = {
          ...session.messages[idx],
          id: realId,
          public_id: payload.public_id as string | undefined,
          content: realContent,
          attachments: realAttachments,
        };
      } else {
        session.messages.push({
          id: realId,
          public_id: payload.public_id as string | undefined,
          ...fk,
          role: "user",
          content: realContent,
          tool_calls: null,
          created_at: now,
          attachments: realAttachments,
        });
      }
    } else if (ev.event === "delta") {
      session.pendingContent += payload.content as string;
    } else if (ev.event === "reasoning") {
      session.pendingReasoning += payload.content as string;
    } else if (ev.event === "usage") {
      const usage: UsageReport = {
        prompt_tokens: (payload.prompt_tokens as number) ?? 0,
        completion_tokens: (payload.completion_tokens as number) ?? 0,
        total_tokens: (payload.total_tokens as number) ?? 0,
      };
      session.pendingUsage = usage;
      session.lastUsage = usage;
      // If the assistant message it refers to is already in the buffer
      // (e.g. legacy ordering), patch it in place.
      const messageId = payload.message_id as number | undefined;
      if (typeof messageId === "number") {
        const idx = session.messages.findIndex((m) => m.id === messageId);
        if (idx >= 0) {
          session.messages[idx] = {
            ...session.messages[idx],
            prompt_tokens: usage.prompt_tokens,
            completion_tokens: usage.completion_tokens,
          };
        }
      }
    } else if (ev.event === "tool_calls") {
      const assistantId = payload.assistant_id as number;
      const calls = payload.calls as Array<{
        id: string;
        name: string;
        arguments: string;
      }>;
      const usage = session.pendingUsage;
      session.pendingUsage = null;
      session.messages.push({
        id: assistantId,
        public_id: payload.public_id as string | undefined,
        ...fk,
        role: "assistant",
        content: session.pendingContent,
        reasoning: session.pendingReasoning.trim() || null,
        tool_calls: JSON.stringify(
          calls.map((c) => ({
            id: c.id,
            type: "function",
            function: { name: c.name, arguments: c.arguments },
          })),
        ),
        prompt_tokens: usage?.prompt_tokens ?? null,
        completion_tokens: usage?.completion_tokens ?? null,
        created_at: now,
      });
      for (const c of calls) {
        session.messages.push({
          id: -Math.abs(hashString(c.id)),
          ...fk,
          role: "tool",
          content: "",
          tool_calls: JSON.stringify({
            tool_call_id: c.id,
            name: c.name,
            arguments: c.arguments,
            is_error: false,
            pending: true,
          }),
          created_at: now,
        });
      }
      session.pendingContent = "";
      session.pendingReasoning = "";
    } else if (ev.event === "tool_result") {
      const tcId = payload.tool_call_id as string;
      const messageId = payload.message_id as number;
      const known = session.messages.some(
        (m) => m.role === "tool" && parseToolMeta(m.tool_calls)?.tool_call_id === tcId,
      );
      // A resumed turn settles calls whose rows this buffer never held (they
      // were parked on an approval, possibly before a reload).
      if (!known) {
        session.messages.push({
          id: messageId,
          ...fk,
          role: "tool",
          content: payload.content as string,
          tool_calls: JSON.stringify({
            tool_call_id: tcId,
            name: payload.name,
            arguments: payload.arguments,
            is_error: Boolean(payload.is_error),
            pending: false,
            ...(payload.link ? { link: payload.link } : {}),
          }),
          created_at: now,
        });
      }
      session.messages = session.messages.map((m) => {
        if (m.role !== "tool" || !m.tool_calls) return m;
        let meta: Record<string, unknown>;
        try {
          meta = JSON.parse(m.tool_calls);
        } catch {
          return m;
        }
        if (meta.tool_call_id !== tcId) return m;
        return {
          ...m,
          id: messageId,
          content: payload.content as string,
          tool_calls: JSON.stringify({
            ...meta,
            is_error: Boolean(payload.is_error),
            pending: false,
            ...(payload.link ? { link: payload.link } : {}),
          }),
        };
      });
    } else if (ev.event === "approval_required") {
      // The turn parked: these calls are waiting on the user, not running.
      const rows = (payload.approvals as ToolApproval[] | undefined) ?? [];
      const parked = new Set(rows.map((r) => r.tool_call_id));
      session.messages = session.messages.filter((m) => {
        if (m.role !== "tool") return true;
        const meta = parseToolMeta(m.tool_calls);
        return !(meta?.pending && meta.tool_call_id && parked.has(meta.tool_call_id));
      });
      this.approvalMap.set(session.key, rows);
    } else if (ev.event === "system") {
      session.messages.push({
        id: -Date.now(),
        ...fk,
        role: "system",
        content: payload.message as string,
        tool_calls: null,
        created_at: now,
      });
    } else if (ev.event === "mcp_auth_required") {
      // A background MCP connect needs an interactive sign-in. Surface it via
      // the app-global banner rather than as an inert system message.
      mcpAuthStore.report(
        (payload.server as string) ?? "workiq",
        (payload.message as string) ?? "Sign-in required.",
      );
    } else if (ev.event === "done") {
      const usage = session.pendingUsage;
      session.pendingUsage = null;
      session.messages.push({
        id: payload.id as number,
        public_id: payload.public_id as string | undefined,
        ...fk,
        role: "assistant",
        content: payload.content as string,
        reasoning: session.pendingReasoning.trim() || null,
        tool_calls: null,
        prompt_tokens: usage?.prompt_tokens ?? null,
        completion_tokens: usage?.completion_tokens ?? null,
        model: (payload.model as string | null) ?? null,
        provider: (payload.provider as string | null) ?? null,
        elapsed_ms: (payload.elapsed_ms as number | null) ?? null,
        created_at: now,
      });
      session.pendingContent = "";
      session.pendingReasoning = "";
    } else if (ev.event === "suggestions") {
      // Emitted right after `done`; patch the just-created assistant turn with
      // the follow-up chips (matched by the persisted message id).
      const messageId = payload.message_id as number | undefined;
      const items = (payload.items as string[] | undefined) ?? [];
      if (typeof messageId === "number") {
        const idx = session.messages.findIndex((m) => m.id === messageId);
        if (idx >= 0) {
          session.messages[idx] = { ...session.messages[idx], suggestions: items };
        }
      }
    } else if (ev.event === "error") {
      session.turnFailed = true;
      session.messages.push({
        id: -Date.now(),
        ...fk,
        role: "system",
        content: `Error: ${payload.message as string}`,
        tool_calls: null,
        is_error: true,
        created_at: now,
      });
    }
    // Always publish a fresh array reference so React memos that depend on
    // `bufferedMessages(...)` recompute. Several branches above mutate the
    // list in place (push / index assignment); without this, the final
    // assistant turn after a tool round never appears until the topic is
    // reloaded.
    session.messages = [...session.messages];
    this.notify();
  }
}

export const streamStore = new StreamStore();

/**
 * Combine the persisted message window with the live buffered turn, dropping any
 * persisted rows the buffer already owns. When a brand-new conversation starts,
 * the backend persists the user turn immediately, so a panel that mounts
 * mid-stream can race a first-page fetch that already includes it — while the
 * same turn also lives in the buffer (reconciled to its real id by the
 * `user_message` event). Deduping by id keeps that first turn from rendering
 * twice; for an established conversation there is no overlap and this is a no-op.
 *
 * Before that event arrives the buffered prompt still carries its optimistic
 * (negative) id, so it is matched against the persisted tail by content instead.
 * Only the tail counts: an earlier identical prompt ("yes") must not hide it.
 */
export function mergeConversation(
  persisted: Message[],
  buffered: Message[],
): Message[] {
  if (buffered.length === 0) return persisted;
  const bufferedIds = new Set(buffered.map((m) => m.id));
  const deduped = persisted.filter((m) => !bufferedIds.has(m.id));
  const tailPrompts = new Set<string>();
  for (let i = deduped.length - 1; i >= 0 && deduped[i].role === "user"; i--) {
    tailPrompts.add(deduped[i].content);
  }
  if (tailPrompts.size === 0) return [...deduped, ...buffered];
  return [
    ...deduped,
    ...buffered.filter(
      (m) => !(m.id < 0 && m.role === "user" && tailPrompts.has(m.content)),
    ),
  ];
}

export function useStreamVersion(): number {
  return useStoreVersion(streamStore);
}

/**
 * One conversation's live stream state, re-rendering on every store change.
 * Read through a hook so the React Compiler treats the values as frozen and
 * can keep the memos that depend on them.
 */
export function useStreamView(key: string) {
  useStreamVersion();
  return {
    streaming: streamStore.isStreaming(key),
    pendingContent: streamStore.pendingContent(key),
    pendingReasoning: streamStore.pendingReasoning(key),
    queued: streamStore.queued(key),
    buffered: streamStore.bufferedMessages(key),
    hasSession: streamStore.hasSession(key),
  };
}
