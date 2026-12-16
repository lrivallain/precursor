import { afterEach, describe, expect, it, vi } from "vitest";
import {
  composerPluginStore,
  handOffToPlugins,
  mayHandOff,
  registerComposerPlugin,
  type ComposerPlugin,
} from "./composerPlugins";

const chat = { kind: "chat" as const, id: 7, publicId: "c-7" };
const offs: (() => void)[] = [];

function register(plugin: ComposerPlugin): () => void {
  const off = registerComposerPlugin(plugin);
  offs.push(off);
  return off;
}

afterEach(() => {
  while (offs.length) offs.pop()?.();
});

describe("composer plugin registry", () => {
  it("lists plugins in registration order and notifies on change", () => {
    const listener = vi.fn();
    const unsubscribe = composerPluginStore.subscribe(listener);
    register({ id: "a" });
    register({ id: "b" });
    expect(composerPluginStore.all().map((p) => p.id)).toEqual(["a", "b"]);
    expect(listener).toHaveBeenCalledTimes(2);
    unsubscribe();
  });

  it("re-checks every composer when the same entry registers again, and the first unregister still works", () => {
    const listener = vi.fn();
    const unsubscribe = composerPluginStore.subscribe(listener);
    const plugin = { id: "a" };
    const off = register(plugin);
    register(plugin);
    expect(listener).toHaveBeenCalledTimes(2);
    off();
    expect(composerPluginStore.all()).toEqual([]);
    unsubscribe();
  });

  it("replaces a plugin registered again under the same id", () => {
    register({ id: "a" });
    const second = { id: "a", onSend: () => true };
    register(second);
    expect(composerPluginStore.all()).toEqual([second]);
  });

  it("leaves a replacement in place when the replaced entry unregisters", () => {
    const offFirst = register({ id: "a" });
    const second = { id: "a" };
    register(second);
    offFirst();
    expect(composerPluginStore.all()).toEqual([second]);
  });
});

describe("mayHandOff", () => {
  const taker: ComposerPlugin = { id: "t", onSend: () => true };
  const plain = { attachments: false, command: false };

  it("offers plain text when a plugin takes sends", () => {
    expect(mayHandOff("hello", plain, [taker])).toBe(true);
  });

  it("keeps blank drafts, commands and attachments to the normal send", () => {
    expect(mayHandOff("  ", plain, [taker])).toBe(false);
    expect(mayHandOff("/rename x", { attachments: false, command: true }, [taker])).toBe(false);
    expect(mayHandOff("see file", { attachments: true, command: false }, [taker])).toBe(false);
  });

  it("is false when no plugin takes sends", () => {
    expect(mayHandOff("hello", plain, [{ id: "strip-only" }])).toBe(false);
  });
});

describe("handOffToPlugins", () => {
  it("stops at the first plugin that takes the message", async () => {
    const declines = vi.fn(() => false);
    const takes = vi.fn(async () => true);
    const after = vi.fn(() => true);
    const plugins = [{ id: "a", onSend: declines }, { id: "b", onSend: takes }, { id: "c", onSend: after }];
    expect(await handOffToPlugins("hi", chat, plugins)).toBe(true);
    expect(declines).toHaveBeenCalledWith("hi", chat);
    expect(takes).toHaveBeenCalledWith("hi", chat);
    expect(after).not.toHaveBeenCalled();
  });

  it("falls back when every plugin declines", async () => {
    expect(await handOffToPlugins("hi", chat, [{ id: "a", onSend: () => false }, { id: "b" }])).toBe(false);
  });

  it("treats a throwing handler as declining", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const plugins = [
      { id: "broken", onSend: () => { throw new Error("boom"); } },
      { id: "ok", onSend: () => true },
    ];
    expect(await handOffToPlugins("hi", chat, plugins)).toBe(true);
    expect(error).toHaveBeenCalledOnce();
    error.mockRestore();
  });
});
