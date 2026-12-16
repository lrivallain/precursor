import { afterEach, describe, expect, it, vi } from "vitest";
import { composerActionsFor, runComposerAction } from "./composerActions";
import type { ComposerAction, ComposerPlugin } from "./composerPlugins";

const topic = { kind: "topic" as const, id: 3, publicId: "t-3" };
const chat = { kind: "chat" as const, id: 7, publicId: "c-7" };
const Icon = () => null;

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
    expect(composerActionsFor(topic, plugins).map((s) => s.key)).toEqual(["a:one", "a:two", "c:one"]);
  });

  it("hides an action whose visible() says no for this conversation", () => {
    const onlyChats = action("voice", { visible: (c) => c.kind === "chat" });
    const plugins: ComposerPlugin[] = [{ id: "j", actions: [onlyChats] }];
    expect(composerActionsFor(topic, plugins)).toEqual([]);
    expect(composerActionsFor(chat, plugins)).toEqual([{ key: "j:voice", pluginId: "j", action: onlyChats }]);
  });

  it("hides and logs an action whose visible() throws", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const broken = action("x", {
      visible: () => {
        throw new Error("boom");
      },
    });
    const plugins: ComposerPlugin[] = [{ id: "p", actions: [broken, action("y")] }];
    expect(composerActionsFor(topic, plugins).map((s) => s.key)).toEqual(["p:y"]);
    expect(error).toHaveBeenCalledOnce();
  });

  it("keeps the first of two actions sharing an id within a plugin", () => {
    const first = action("dup");
    const plugins: ComposerPlugin[] = [{ id: "p", actions: [first, action("dup")] }];
    expect(composerActionsFor(topic, plugins).map((s) => s.action)).toEqual([first]);
  });
});

describe("runComposerAction", () => {
  it("runs the action with the conversation", async () => {
    const run = vi.fn();
    await runComposerAction({ pluginId: "p", action: action("go", { run }) }, chat);
    expect(run).toHaveBeenCalledWith(chat);
  });

  it("logs a run that throws or rejects instead of failing", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const throws = action("a", {
      run: () => {
        throw new Error("sync");
      },
    });
    const rejects = action("b", { run: () => Promise.reject(new Error("async")) });
    await expect(runComposerAction({ pluginId: "p", action: throws }, topic)).resolves.toBeUndefined();
    await expect(runComposerAction({ pluginId: "p", action: rejects }, topic)).resolves.toBeUndefined();
    expect(error).toHaveBeenCalledTimes(2);
  });
});
