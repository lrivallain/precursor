import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { composerDraftStore } from "./composerDraftStore";
import { handOffDraft } from "./composerHandOff";
import { registerComposerPlugin } from "./composerPlugins";

const KEY = "chat:41";
const conversation = { kind: "chat" as const, id: 41, publicId: "c-41" };
let release: () => void = () => {};
let unregister: () => void = () => {};
let accept = true;
const onSend = vi.fn(() => accept);

function args(overrides: Partial<Parameters<typeof handOffDraft>[0]> = {}) {
  return {
    key: KEY,
    text: composerDraftStore.draft(KEY).text,
    attachments: false,
    command: false,
    conversation,
    flush: async () => true,
    ...overrides,
  };
}

beforeEach(() => {
  const off = composerDraftStore.retain(KEY);
  release = () => void off();
  composerDraftStore.setText(KEY, "  turn the lights on ");
  accept = true;
  onSend.mockClear();
  unregister = registerComposerPlugin({ id: "voice", onSend });
});

afterEach(() => {
  unregister();
  release();
});

describe("handOffDraft", () => {
  it("gives trimmed text to the plugin and clears the draft", async () => {
    expect(await handOffDraft(args())).toBe(true);
    expect(onSend).toHaveBeenCalledWith("turn the lights on", conversation);
    expect(composerDraftStore.draft(KEY).text).toBe("");
  });

  it("lets the normal send run when the plugin declines", async () => {
    accept = false;
    expect(await handOffDraft(args())).toBe(false);
    expect(composerDraftStore.draft(KEY).text).toBe("  turn the lights on ");
  });

  it("never offers commands, attachments or a conversation without a public id", async () => {
    expect(await handOffDraft(args({ command: true }))).toBe(false);
    expect(await handOffDraft(args({ attachments: true }))).toBe(false);
    expect(await handOffDraft(args({ conversation: null }))).toBe(false);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("stops dictation before offering, not when nothing is offered", async () => {
    const beforeOffer = vi.fn();
    await handOffDraft(args({ command: true, beforeOffer }));
    expect(beforeOffer).not.toHaveBeenCalled();
    await handOffDraft(args({ beforeOffer }));
    expect(beforeOffer).toHaveBeenCalledOnce();
  });

  it("keeps what was typed while the plugin took the message", async () => {
    let finish: (taken: boolean) => void = () => {};
    onSend.mockImplementationOnce(() => new Promise<boolean>((resolve) => (finish = resolve)) as never);
    const pending = handOffDraft(args());
    await vi.waitFor(() => expect(onSend).toHaveBeenCalled());
    composerDraftStore.setText(KEY, "and the heating");
    finish(true);
    expect(await pending).toBe(true);
    expect(composerDraftStore.draft(KEY).text).toBe("and the heating");
  });

  it("keeps only what was appended while the plugin took the message", async () => {
    let finish: (taken: boolean) => void = () => {};
    onSend.mockImplementationOnce(() => new Promise<boolean>((resolve) => (finish = resolve)) as never);
    const pending = handOffDraft(args());
    await vi.waitFor(() => expect(onSend).toHaveBeenCalled());
    composerDraftStore.setText(KEY, (d) => `${d} please`);
    finish(true);
    expect(await pending).toBe(true);
    expect(composerDraftStore.draft(KEY).text).toBe("please");
  });

  it("offers a draft once while its hand-off runs", async () => {
    let finish: (taken: boolean) => void = () => {};
    onSend.mockImplementationOnce(() => new Promise<boolean>((resolve) => (finish = resolve)) as never);
    const first = handOffDraft(args());
    await vi.waitFor(() => expect(onSend).toHaveBeenCalled());
    expect(await handOffDraft(args())).toBe(true);
    finish(true);
    expect(await first).toBe(true);
    expect(onSend).toHaveBeenCalledOnce();
  });

  it("doesn't fall back to the normal send with a draft edited meanwhile", async () => {
    let finish: (taken: boolean) => void = () => {};
    onSend.mockImplementationOnce(() => new Promise<boolean>((resolve) => (finish = resolve)) as never);
    const pending = handOffDraft(args());
    await vi.waitFor(() => expect(onSend).toHaveBeenCalled());
    composerDraftStore.setText(KEY, "something else");
    finish(false);
    expect(await pending).toBe(true);
    expect(composerDraftStore.draft(KEY).text).toBe("something else");
  });

  it("keeps the draft and stops when the pending rewind fails", async () => {
    expect(await handOffDraft(args({ flush: async () => false }))).toBe(true);
    expect(onSend).not.toHaveBeenCalled();
    expect(composerDraftStore.draft(KEY).text).toBe("  turn the lights on ");
  });
});
