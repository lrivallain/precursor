import { afterEach, describe, expect, it, vi } from "vitest";
import {
  isActive,
  messageActionStore,
  messageActionsFor,
  registerMessageAction,
  runMessageAction,
  type ActionMessage,
  type MessageAction,
} from "./messageActions";
import type { OverlayHost } from "./plugins";

const conversation = { kind: "topic" as const, id: 3, publicId: "t-3" };
const reply: ActionMessage = { id: 10, publicId: "m-10", role: "assistant", kind: null, content: "Hello", conversation };
const prompt: ActionMessage = { ...reply, id: 9, publicId: "m-9", role: "user" };
const Icon = () => null;
const noop = () => {};
const host: OverlayHost = { activeSection: "topics", openSection: noop, openTopic: noop, openChat: noop, openAgent: noop };

function action(id: string, extra: Partial<MessageAction> = {}): MessageAction {
  return { id, label: id, icon: Icon, run: () => {}, ...extra };
}

const unregisters: (() => void)[] = [];
afterEach(() => {
  unregisters.splice(0).forEach((u) => u());
  vi.restoreAllMocks();
});

describe("messageActionsFor", () => {
  it("shows an action on assistant replies only by default", () => {
    const read = action("read");
    expect(messageActionsFor(reply, [read])).toEqual([read]);
    expect(messageActionsFor(prompt, [read])).toEqual([]);
  });

  it("lets visible() choose, user messages included", () => {
    const everywhere = action("all", { visible: () => true });
    const voiceOnly = action("voice", { visible: (m) => m.kind === "jarvis.voice" });
    expect(messageActionsFor(prompt, [everywhere, voiceOnly])).toEqual([everywhere]);
    expect(messageActionsFor({ ...reply, kind: "jarvis.voice" }, [everywhere, voiceOnly])).toEqual([everywhere, voiceOnly]);
  });

  it("hides and logs once an action whose visible() throws", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const broken = action("x", {
      visible: () => {
        throw new Error("boom");
      },
    });
    const ok = action("y");
    expect(messageActionsFor(reply, [broken, ok])).toEqual([ok]);
    messageActionsFor(reply, [broken, ok]); // the next render says nothing new
    expect(error).toHaveBeenCalledOnce();
  });

  it("drops and logs once a malformed entry", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const noRun = { id: "no-run", label: "x", icon: Icon } as unknown as MessageAction;
    const ok = action("ok");
    const entries = [noRun, null as unknown as MessageAction, ok];
    expect(messageActionsFor(reply, entries)).toEqual([ok]);
    messageActionsFor(reply, entries);
    expect(error).toHaveBeenCalledTimes(2);
  });
});

describe("registerMessageAction", () => {
  it("keeps registration order and replaces an action registered again under its id", () => {
    const first = action("a");
    const second = action("b");
    const again = action("a", { label: "new" });
    unregisters.push(registerMessageAction(first), registerMessageAction(second), registerMessageAction(again));
    expect(messageActionStore.all()).toEqual([again, second]);
  });

  it("leaves a replacement alone when the replaced one unregisters", () => {
    const stale = registerMessageAction(action("a"));
    const fresh = action("a", { label: "new" });
    unregisters.push(registerMessageAction(fresh));
    stale();
    expect(messageActionStore.all()).toEqual([fresh]);
  });

  it("unregisters", () => {
    registerMessageAction(action("a"))();
    expect(messageActionStore.all()).toEqual([]);
  });
});

describe("runMessageAction", () => {
  it("passes the message and the host", async () => {
    const run = vi.fn();
    await runMessageAction(action("a", { run }), reply, host);
    expect(run).toHaveBeenCalledWith(reply, host);
  });

  it("logs a throw or a rejection instead of passing it on", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const throws = action("t", {
      run: () => {
        throw new Error("sync");
      },
    });
    const rejects = action("r", { run: () => Promise.reject(new Error("async")) });
    await expect(runMessageAction(throws, reply, host)).resolves.toBeUndefined();
    await expect(runMessageAction(rejects, reply, host)).resolves.toBeUndefined();
    expect(error).toHaveBeenCalledTimes(2);
  });
});

describe("isActive", () => {
  it("is false without active(), and when active() throws (logged once)", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(isActive(action("a"), reply)).toBe(false);
    const playing = action("p", { active: (m) => m.publicId === "m-10" });
    expect(isActive(playing, reply)).toBe(true);
    expect(isActive(playing, prompt)).toBe(false);
    const broken = action("b", {
      active: () => {
        throw new Error("boom");
      },
    });
    expect(isActive(broken, reply)).toBe(false);
    isActive(broken, reply);
    expect(error).toHaveBeenCalledOnce();
  });
});
