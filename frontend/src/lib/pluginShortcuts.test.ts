import { afterEach, describe, expect, it, vi } from "vitest";
import type { OverlayHost } from "./plugins";
import {
  pluginShortcutChanges,
  pluginShortcutFor,
  pluginShortcutGroups,
  pluginShortcuts,
  registerShortcut,
  runPluginShortcut,
  type PluginShortcut,
  type ShortcutSections,
} from "./pluginShortcuts";
import { bareKey, modKey } from "./shortcuts";

// The node environment has no KeyboardEvent; the matchers read these fields only.
function key(k: string, init: Partial<KeyboardEvent> = {}): KeyboardEvent {
  return { key: k, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, repeat: false, ...init } as KeyboardEvent;
}

function shortcut(id: string, extra: Partial<PluginShortcut> = {}): PluginShortcut {
  return { id, keys: ["Mod", "Shift", "J"], description: `Run ${id}`, matches: modKey("j", true), run: () => {}, ...extra };
}

const noSections: ShortcutSections = { enabled: [], isSection: () => false };
const pick = (e: KeyboardEvent, list: PluginShortcut[], typing = false, sections = noSections) =>
  pluginShortcutFor(e, list, { typing, sections })?.id ?? null;

afterEach(() => vi.restoreAllMocks());

describe("pluginShortcutFor", () => {
  it("picks the shortcut a key press matches, with ⌘ or Ctrl", () => {
    const list = [shortcut("p1.voice")];
    expect(pick(key("J", { ctrlKey: true, shiftKey: true }), list)).toBe("p1.voice");
    expect(pick(key("J", { metaKey: true, shiftKey: true }), list)).toBe("p1.voice");
    expect(pick(key("j", { ctrlKey: true }), list)).toBeNull();
    expect(pick(key("J", { shiftKey: true }), list)).toBeNull();
  });

  it("runs a chord while typing, and skips a not-typing key there", () => {
    const space = shortcut("p1.talk", { keys: ["Space"], matches: bareKey(" "), scope: "not-typing" });
    const list = [shortcut("p1.voice"), space];
    expect(pick(key("J", { ctrlKey: true, shiftKey: true }), list, true)).toBe("p1.voice");
    expect(pick(key(" "), list, false)).toBe("p1.talk");
    expect(pick(key(" "), list, true)).toBeNull();
  });

  it("treats a bare key given the anywhere scope as not-typing", () => {
    const list = [shortcut("p1.bare", { matches: bareKey("j") })];
    expect(pick(key("j"), list, false)).toBe("p1.bare");
    expect(pick(key("j"), list, true)).toBeNull();
  });

  it("leaves a key a core shortcut reads to core, and warns once", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const list = [shortcut("p1.palette", { matches: modKey("k") })];
    expect(pick(key("k", { metaKey: true }), list)).toBeNull();
    expect(pick(key("k", { metaKey: true }), list)).toBeNull();
    expect(pick(key("?"), [shortcut("p1.help", { matches: bareKey("?") })])).toBeNull();
    expect(warn).toHaveBeenCalledTimes(2);
    expect(warn.mock.calls[0][0]).toContain('"p1.palette" collides with the app\'s "palette"');
  });

  it("leaves core the keys it reads without a matcher: Escape and the t sequence", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(pick(key("Escape"), [shortcut("p1.stop", { matches: bareKey("Escape") })])).toBeNull();
    expect(pick(key("Escape", { shiftKey: true }), [shortcut("p1.stop", { matches: bareKey("Escape") })])).toBeNull();
    expect(pick(key("t"), [shortcut("p1.t", { matches: bareKey("t") })])).toBeNull();
    expect(warn.mock.calls.map((c) => c[0])).toEqual([
      'Precursor: plugin shortcut "p1.stop" collides with the app\'s "escape" shortcut and is skipped.',
      'Precursor: plugin shortcut "p1.t" collides with the app\'s "tabNew" shortcut and is skipped.',
    ]);
  });

  it("leaves a bare Space or Enter on a focused control to the control, not a chord", () => {
    const list = [shortcut("p1.talk", { keys: ["Space"], matches: bareKey(" "), scope: "not-typing" }), shortcut("p1.voice")];
    const onControl = (e: KeyboardEvent) => pluginShortcutFor(e, list, { typing: false, onControl: true, sections: noSections })?.id ?? null;
    expect(onControl(key(" "))).toBeNull();
    expect(onControl(key("J", { ctrlKey: true, shiftKey: true }))).toBe("p1.voice");
  });

  it("gives a key two plugins match to the one registered first, and warns once", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const list = [shortcut("p1.first"), shortcut("p2.second")];
    const e = key("J", { ctrlKey: true, shiftKey: true });
    expect(pick(e, list)).toBe("p1.first");
    expect(pick(e, list)).toBe("p1.first");
    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn.mock.calls[0][0]).toContain('"p2.second" collides with "p1.first"');
  });

  it("treats a throwing matcher as no match, and warns once", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const broken = shortcut("p1.broken", {
      matches: () => {
        throw new Error("boom");
      },
    });
    const list = [broken, shortcut("p2.ok")];
    const e = key("J", { ctrlKey: true, shiftKey: true });
    expect(pick(e, list)).toBe("p2.ok");
    expect(pick(e, list)).toBe("p2.ok");
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("runs a plugin's shortcut only while its section is enabled", () => {
    const list = [shortcut("kanban.go")];
    const e = key("J", { ctrlKey: true, shiftKey: true });
    const disabled: ShortcutSections = { enabled: [], isSection: (id) => id === "kanban" };
    const enabled: ShortcutSections = { enabled: [{ id: "kanban", label: "Kanban" }], isSection: () => true };
    expect(pick(e, list, false, disabled)).toBeNull();
    expect(pick(e, list, false, enabled)).toBe("kanban.go");
    // A plugin without a section of its own: always on.
    expect(pick(e, list, false, noSections)).toBe("kanban.go");
  });
});

describe("pluginShortcutGroups", () => {
  it("groups by plugin: sections' order and labels, then the others as registered", () => {
    const list = [
      shortcut("solo.one", { keys: ["Alt", "1"] }),
      shortcut("jarvis.talk", { keys: ["Space"] }),
      shortcut("kanban.go"),
      shortcut("jarvis.voice"),
      shortcut("other.two"),
      shortcut("hidden.x"),
    ];
    const sections: ShortcutSections = {
      enabled: [
        { id: "kanban", label: "Kanban" },
        { id: "jarvis", label: "Jarvis" },
      ],
      isSection: (id) => ["kanban", "jarvis", "hidden"].includes(id),
    };
    const groups = pluginShortcutGroups(list, sections, false);
    expect(groups.map((g) => g.title)).toEqual(["Kanban", "Jarvis", "solo", "other"]);
    expect(groups[1].entries.map((e) => e.id)).toEqual(["jarvis.talk", "jarvis.voice"]);
    expect(groups[0].entries[0]).toEqual({ id: "kanban.go", keys: ["Ctrl", "Shift", "J"], description: "Run kanban.go" });
    expect(pluginShortcutGroups(list, sections, true)[0].entries[0].keys).toEqual(["⌘", "⇧", "J"]);
  });
});

describe("registerShortcut", () => {
  it("adds and removes a shortcut, telling the help each time", () => {
    let changes = 0;
    const stop = pluginShortcutChanges.subscribe(() => changes++);
    const off = registerShortcut(shortcut("reg-test.a"));
    expect(pluginShortcuts().map((s) => s.id)).toContain("reg-test.a");
    off();
    expect(pluginShortcuts().map((s) => s.id)).not.toContain("reg-test.a");
    expect(changes).toBe(2);
    stop();
  });

  it("leaves a newer registration of the same id to an old unregister", () => {
    const offOld = registerShortcut(shortcut("reg-test.b", { description: "old" }));
    const offNew = registerShortcut(shortcut("reg-test.b", { description: "new" }));
    offOld();
    expect(pluginShortcuts().find((s) => s.id === "reg-test.b")?.description).toBe("new");
    offNew();
    expect(pluginShortcuts().find((s) => s.id === "reg-test.b")).toBeUndefined();
  });
});

describe("runPluginShortcut", () => {
  const noop = () => {};
  const host: OverlayHost = { activeSection: "topics", openSection: noop, openTopic: noop, openChat: noop, openAgent: noop };

  it("hands the host and the key press to run, and logs a throw or a rejection", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const e = key(" ");
    const run = vi.fn();
    runPluginShortcut(shortcut("p1.ok", { run }), host, e);
    expect(run).toHaveBeenCalledWith(host, e);
    runPluginShortcut(shortcut("p1.throws", { run: () => { throw new Error("boom"); } }), host, e);
    runPluginShortcut(shortcut("p1.rejects", { run: () => Promise.reject(new Error("later")) }), host, e);
    await Promise.resolve();
    await Promise.resolve();
    expect(error.mock.calls.map((c) => c[0])).toEqual([
      'Precursor: plugin shortcut "p1.throws" failed',
      'Precursor: plugin shortcut "p1.rejects" failed',
    ]);
  });
});
