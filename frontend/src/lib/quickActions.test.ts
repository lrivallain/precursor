import { afterEach, describe, expect, it, vi } from "vitest";
import type { OverlayHost, QuickActionPlugin } from "./plugins";
import { CORE_ACTIONS, DEFAULT_TILE_COLORS, dockActions, runQuickAction } from "./quickActions";

const icon = () => null;
const noop = () => {};
const host: OverlayHost = { activeSection: "topics", openSection: noop, openTopic: noop, openChat: noop, openAgent: noop };

function plugin(id: string, extra: Partial<QuickActionPlugin> = {}): QuickActionPlugin {
  return { id, label: `New ${id}`, icon, run: () => {}, ...extra };
}

describe("dockActions", () => {
  it("lists every core tile, New chat next to the launcher, when everything is on", () => {
    const tiles = dockActions({ agentsEnabled: true, liveEnabled: true, plugins: [] });
    expect(tiles.map((t) => t.key)).toEqual(CORE_ACTIONS.map((a) => a.section));
    expect(tiles.at(-1)?.section).toBe("chats");
  });

  it("drops Live without live, and Agents and Workflows without agents", () => {
    const sections = (agentsEnabled: boolean, liveEnabled: boolean) =>
      dockActions({ agentsEnabled, liveEnabled, plugins: [] }).map((t) => t.section);
    expect(sections(true, false)).not.toContain("live");
    expect(sections(false, true)).toEqual(["workspaces", "steps", "live", "topics", "chats"]);
  });

  it("puts plugins' tiles at the far end, in the order given, before core's", () => {
    const tiles = dockActions({
      agentsEnabled: false,
      liveEnabled: false,
      plugins: [plugin("jarvis"), plugin("kanban")],
    });
    expect(tiles.map((t) => t.key)).toEqual([
      "plugin:jarvis",
      "plugin:kanban",
      "workspaces",
      "steps",
      "topics",
      "chats",
    ]);
    expect(tiles[0]).toMatchObject({ kind: "plugin", section: "jarvis", label: "New jarvis" });
  });

  it("gives a plugin's tile the app accent unless it brings its own shades", () => {
    const [plain, tinted] = dockActions({
      agentsEnabled: true,
      liveEnabled: true,
      plugins: [plugin("a"), plugin("b", { colors: ["#fff", "#000"] })],
    });
    expect(plain.colors).toBe(DEFAULT_TILE_COLORS);
    expect(tinted.colors).toEqual(["#fff", "#000"]);
  });
});

describe("runQuickAction", () => {
  afterEach(() => vi.restoreAllMocks());

  it("hands the action the host", () => {
    const run = vi.fn();
    runQuickAction(plugin("a", { run }), host);
    expect(run).toHaveBeenCalledWith(host);
  });

  it("logs a throw instead of raising it", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const boom = new Error("boom");
    expect(() =>
      runQuickAction(plugin("a", { run: () => { throw boom; } }), host),
    ).not.toThrow();
    expect(error).toHaveBeenCalledWith(expect.stringContaining('"a"'), boom);
  });

  it("logs a rejected promise", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const boom = new Error("later");
    runQuickAction(plugin("b", { run: () => Promise.reject(boom) }), host);
    await vi.waitFor(() => expect(error).toHaveBeenCalledWith(expect.stringContaining('"b"'), boom));
  });
});
