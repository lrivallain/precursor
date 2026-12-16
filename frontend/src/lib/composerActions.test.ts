import { afterEach, describe, expect, it, vi } from "vitest";
import { actionName, composerActionsFor, runComposerAction } from "./composerActions";
import type { ComposerAction, ComposerPlugin } from "./composerPlugins";
import type { OverlayHost } from "./plugins";

const topic = { kind: "topic" as const, id: 3, publicId: "t-3" };
const chat = { kind: "chat" as const, id: 7, publicId: "c-7" };
const Icon = () => null;
const noop = () => {};
const host: OverlayHost = { activeSection: "topics", openSection: noop, openTopic: noop, openChat: noop, openAgent: noop };

function action(id: string, extra: Partial<ComposerAction> = {}): ComposerAction {
  return { id, label: id, icon: Icon, run: () => {}, ...extra };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("composerActionsFor", () => {
  it("lists actions in plugin order, then each plugin's order", () => {
    const plugins: ComposerPlugin[] = [
      { id: "a", actions: [action("one"), action("two")] },
      { id: "b" },
      { id: "c", actions: [action("one")] },
    ];
    expect(composerActionsFor(topic, plugins).map(actionName)).toEqual(["a:one", "a:two", "c:one"]);
  });

  it("hides an action whose visible() says no for this conversation", () => {
    const onlyChats = action("voice", { visible: (c) => c.kind === "chat" });
    const plugins: ComposerPlugin[] = [{ id: "j", actions: [onlyChats] }];
    expect(composerActionsFor(topic, plugins)).toEqual([]);
    expect(composerActionsFor(chat, plugins).map((s) => s.action)).toEqual([onlyChats]);
  });

  it("hides and logs an action whose visible() throws", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const broken = action("x", {
      visible: () => {
        throw new Error("boom");
      },
    });
    const plugins: ComposerPlugin[] = [{ id: "p", actions: [broken, action("y")] }];
    expect(composerActionsFor(topic, plugins).map(actionName)).toEqual(["p:y"]);
    expect(error).toHaveBeenCalledOnce();
    composerActionsFor(topic, plugins); // the next render says nothing new
    expect(error).toHaveBeenCalledOnce();
  });

  it("keeps the first of two actions sharing an id within a plugin", () => {
    const first = action("dup");
    const plugins: ComposerPlugin[] = [{ id: "p", actions: [first, action("dup")] }];
    expect(composerActionsFor(topic, plugins).map((s) => s.action)).toEqual([first]);
  });

  it("keeps actions whose ids only collide once joined with their plugin's", () => {
    const plugins: ComposerPlugin[] = [
      { id: "a:b", actions: [action("c")] },
      { id: "a", actions: [action("b:c")] },
    ];
    const shown = composerActionsFor(topic, plugins);
    expect(shown).toHaveLength(2);
    expect(new Set(shown.map((s) => s.key)).size).toBe(2);
  });

  it("skips and logs malformed actions instead of throwing", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const plugins = [
      { id: "obj", actions: {} },
      { id: "bad", actions: [null, { label: "no id", icon: Icon, run: () => {} }, action("ok")] },
    ] as unknown as ComposerPlugin[];
    expect(composerActionsFor(topic, plugins).map(actionName)).toEqual(["bad:ok"]);
    expect(error).toHaveBeenCalledTimes(3);
    composerActionsFor(topic, plugins);
    expect(error).toHaveBeenCalledTimes(3);
  });
});

describe("runComposerAction", () => {
  it("runs the action with the conversation and the host", async () => {
    const run = vi.fn();
    await runComposerAction({ pluginId: "p", action: action("go", { run }) }, chat, host);
    expect(run).toHaveBeenCalledWith(chat, host);
  });

  it("logs a run that throws or rejects instead of failing", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const throws = action("a", {
      run: () => {
        throw new Error("sync");
      },
    });
    const rejects = action("b", { run: () => Promise.reject(new Error("async")) });
    await expect(runComposerAction({ pluginId: "p", action: throws }, topic, host)).resolves.toBeUndefined();
    await expect(runComposerAction({ pluginId: "p", action: rejects }, topic, host)).resolves.toBeUndefined();
    expect(error).toHaveBeenCalledTimes(2);
  });
});
