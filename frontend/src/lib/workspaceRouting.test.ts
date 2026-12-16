import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./api", () => ({
  api: {
    chats: {
      markRead: vi.fn(async () => undefined),
      list: vi.fn(async () => []),
      get: vi.fn(async (id: number) => ({ id })),
    },
    topics: { markRead: vi.fn(async () => undefined), tree: vi.fn(async () => []) },
    agents: { markRead: vi.fn(async () => undefined), list: vi.fn(async () => []) },
  },
}));

import { api } from "./api";
import { overlayHost } from "./overlayHost";
import { openChat, openTopic } from "./sideChats";
import { openStepPlan } from "./stepPlans";
import { openWorkspaceFile } from "./workspaceLink";
import { paletteActions } from "./paletteActions";
import { markViewedRead, streamCompleted } from "./useReadSync";
import { installWorkspaceEvents, MESSAGE_JUMP_EVENT, OPEN_AGENT_EVENT } from "./useWorkspaceEvents";
import { workspaceRegistry, type WorkspaceHandle } from "./workspaceRegistry";
import type { Chat, SearchResult } from "./types";

type FakeHandle = WorkspaceHandle & Record<string, ReturnType<typeof vi.fn>>;

// Every method a spy; `currentlyViewed` and `paletteQuery` answer something.
function fakeHandle(name: string): FakeHandle {
  const fns = new Map<string | symbol, ReturnType<typeof vi.fn>>();
  const answers: Record<string, unknown> = {
    currentlyViewed: { kind: "chat", id: 1 },
    paletteQuery: `query of ${name}`,
  };
  return new Proxy({} as FakeHandle, {
    get(_, key) {
      if (!fns.has(key)) {
        const answer = typeof key === "string" ? answers[key] : undefined;
        fns.set(key, vi.fn(() => answer));
      }
      return fns.get(key);
    },
  });
}

let active: FakeHandle;
let hidden: FakeHandle;
const cleanups: (() => void)[] = [];

beforeEach(() => {
  vi.stubGlobal("window", new EventTarget());
  hidden = fakeHandle("hidden");
  active = fakeHandle("active");
  cleanups.push(workspaceRegistry.register("hidden", { current: hidden }));
  cleanups.push(workspaceRegistry.register("active", { current: active }));
  workspaceRegistry.activate("active");
});

afterEach(() => {
  while (cleanups.length) cleanups.pop()!();
  vi.unstubAllGlobals();
});

function expectOnlyActive(method: keyof WorkspaceHandle, ...args: unknown[]): void {
  expect(active[method]).toHaveBeenCalledWith(...args);
  expect(hidden[method]).not.toHaveBeenCalled();
}

describe("app-level window events", () => {
  it("reach the active workspace only", () => {
    cleanups.push(installWorkspaceEvents());
    const chat = { id: 4 } as Chat;
    openTopic(3);
    openChat(chat);
    window.dispatchEvent(new CustomEvent(OPEN_AGENT_EVENT, { detail: { id: 5 } }));
    window.dispatchEvent(new Event(MESSAGE_JUMP_EVENT));
    openStepPlan(6);
    openWorkspaceFile("docs", "a.md");
    expectOnlyActive("openTopic", 3);
    expectOnlyActive("openChat", chat);
    expectOnlyActive("openAgentEvent", { id: 5, topicId: undefined });
    expectOnlyActive("messageJump");
    expectOnlyActive("openStepPlan", 6);
    expectOnlyActive("openWorkspaceFile", { slug: "docs", path: "a.md", discussion: null });
  });

  it("are dropped when no workspace is active", () => {
    while (cleanups.length) cleanups.pop()!();
    cleanups.push(installWorkspaceEvents());
    expect(() => openTopic(3)).not.toThrow();
  });

  it("stop after cleanup", () => {
    installWorkspaceEvents()();
    openTopic(3);
    expect(active.openTopic).not.toHaveBeenCalled();
  });
});

describe("read sync", () => {
  it("hands a finished stream to the active workspace only", async () => {
    await streamCompleted("chat:7", true);
    await streamCompleted("topic:8", true);
    expectOnlyActive("streamComplete", "chat", 7);
    expect(active.streamComplete).toHaveBeenCalledWith("topic", 8);
  });

  it("asks the active workspace what is on screen", async () => {
    await markViewedRead();
    expect(active.currentlyViewed).toHaveBeenCalled();
    expect(hidden.currentlyViewed).not.toHaveBeenCalled();
  });
});

describe("palette actions", () => {
  it("act on the active workspace only", () => {
    const hit = { section: "topics", entity_id: 2 } as SearchResult;
    paletteActions.navigate("chats");
    paletteActions.goHome();
    paletteActions.openResult(hit, "q");
    paletteActions.openAgent(9);
    paletteActions.newStepPlan();
    expect(paletteActions.initialQuery()).toBe("query of active");
    expectOnlyActive("changeMode", "chats");
    expectOnlyActive("goHome");
    expectOnlyActive("openSearchResult", hit, "q");
    expectOnlyActive("openAgent", 9);
    expectOnlyActive("newStepPlan");
  });

  it("start with an empty query when no workspace is active", () => {
    while (cleanups.length) cleanups.pop()!();
    expect(paletteActions.initialQuery()).toBe("");
  });
});

describe("a plugin's overlay host", () => {
  it("opens a section, a topic, a chat or an agent in the active workspace only", async () => {
    cleanups.push(installWorkspaceEvents());
    const host = overlayHost("topics");
    host.openSection("kanban");
    host.openTopic(3);
    host.openChat(4);
    host.openAgent(5);
    await vi.waitFor(() => expect(active.openChat).toHaveBeenCalled());
    expectOnlyActive("changeMode", "kanban");
    expectOnlyActive("openTopic", 3);
    expectOnlyActive("openChat", { id: 4 });
    expectOnlyActive("openAgentEvent", { id: 5, topicId: undefined });
  });

  it("logs a chat it can't load instead of throwing", async () => {
    cleanups.push(installWorkspaceEvents());
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.mocked(api.chats.get).mockRejectedValueOnce(new Error("404"));
    overlayHost("topics").openChat(99);
    await vi.waitFor(() => expect(warn).toHaveBeenCalled());
    expect(active.openChat).not.toHaveBeenCalled();
    warn.mockRestore();
  });
});
