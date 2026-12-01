import { describe, expect, it } from "vitest";
import { keyCap, matchesShortcut, SHORTCUTS, shortcutGroups, shortcutsWith, type KeyLike, type ShortcutId } from "./shortcuts";
import { LEADER_KEYS, leaderAction } from "./tabLeader";

const CONTEXTS = [
  { mac: true, installed: false },
  { mac: true, installed: true },
  { mac: false, installed: false },
  { mac: false, installed: true },
];

function k(key: string, init: Partial<KeyLike> = {}): KeyLike {
  return { key, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...init };
}

function shownIds(ctx: (typeof CONTEXTS)[number]): Set<ShortcutId> {
  return new Set(shortcutGroups(ctx).flatMap((g) => g.entries.map((e) => e.id)));
}

describe("the shortcut registry and the help", () => {
  it("binds every shortcut that declares its keys, and binds nothing the registry lacks", () => {
    // The handlers' sources, read as text: each matcher in the registry must be
    // used by a handler, so a handler and the help can't drift apart. Handlers
    // name their shortcut by id, which the type of `matchesShortcut` ties to the registry.
    const sources = import.meta.glob(["../**/*.{ts,tsx}", "!../**/*.test.ts", "!./shortcuts.ts"], {
      query: "?raw",
      import: "default",
      eager: true,
    }) as Record<string, string>;
    const used = new Set<string>();
    for (const text of Object.values(sources)) {
      for (const m of text.matchAll(/matchesShortcut\("(\w+)"/g)) used.add(m[1]);
      for (const m of text.matchAll(/\[\s*"(\w+)",\s*"\w+"\s*\]/g)) used.add(m[1]); // useMarkdownEditor's table
      if (text.includes("isSaveShortcut(")) used.add("save");
    }
    const withMatcher = (Object.entries(SHORTCUTS) as [ShortcutId, { matches?: unknown }][]).filter(([, s]) => s.matches).map(([id]) => id);
    for (const id of withMatcher) expect(used, `no handler reads "${id}"`).toContain(id);
    for (const id of used) if (id in SHORTCUTS) expect(withMatcher, `"${id}" has no matcher`).toContain(id as ShortcutId);
  });

  it("shows every registered shortcut in the help", () => {
    const shown = new Set(CONTEXTS.flatMap((ctx) => [...shownIds(ctx)]));
    expect([...shown].sort()).toEqual((Object.keys(SHORTCUTS) as ShortcutId[]).sort());
  });

  it("shows each context only the keys that apply there", () => {
    expect(shownIds({ mac: true, installed: false }).has("appTabNew")).toBe(false);
    expect(shownIds({ mac: true, installed: true }).has("appTabNew")).toBe(true);
    for (const ctx of CONTEXTS) expect(shownIds(ctx).has("tabNew")).toBe(true);
  });

  it("uses the platform's key caps", () => {
    expect(keyCap("Mod", true)).toBe("⌘");
    expect(keyCap("Mod", false)).toBe("Ctrl");
    const palette = shortcutGroups({ mac: false, installed: false })[0].entries.find((e) => e.id === "palette");
    expect(palette?.keys).toEqual(["Ctrl", "K"]);
  });

  it("drives the t sequence: every leader key maps to its action, and the hint lists them", () => {
    for (const [, l] of shortcutsWith("leader")) {
      const key = l.action.kind === "goto" ? "1" : l.key;
      expect(leaderAction({ ...k(key), code: "" })).toEqual(l.action);
    }
    const caps: Record<string, string> = { ArrowLeft: "←", ArrowRight: "→", "Shift+ArrowLeft": "⇧←", "Shift+ArrowRight": "⇧→" };
    expect(LEADER_KEYS.map((l) => l.keys)).toEqual(shortcutsWith("leader").map(([, l]) => caps[l.key] ?? l.key));
  });
});

describe("matchesShortcut", () => {
  it("tells the palette from Ask IQ, with ⌘ or Ctrl", () => {
    expect(matchesShortcut("palette", k("k", { metaKey: true }))).toBe(true);
    expect(matchesShortcut("palette", k("k", { ctrlKey: true }))).toBe(true);
    expect(matchesShortcut("palette", k("K", { metaKey: true, shiftKey: true }))).toBe(false);
    expect(matchesShortcut("askIQ", k("K", { metaKey: true, shiftKey: true }))).toBe(true);
  });

  it("takes bare keys without modifiers only", () => {
    expect(matchesShortcut("newItem", k("n"))).toBe(true);
    expect(matchesShortcut("newItem", k("n", { metaKey: true }))).toBe(false);
    expect(matchesShortcut("help", k("?", { shiftKey: true }))).toBe(true);
    expect(matchesShortcut("paletteSlash", k("/", { altKey: true }))).toBe(false);
  });

  it("matches the editing keys", () => {
    expect(matchesShortcut("save", k("s", { metaKey: true }))).toBe(true);
    expect(matchesShortcut("save", k("s", { metaKey: true, altKey: true }))).toBe(false);
    expect(matchesShortcut("submit", k("Enter", { ctrlKey: true }))).toBe(true);
    expect(matchesShortcut("submit", k("Enter"))).toBe(false);
    expect(matchesShortcut("strike", k("X", { metaKey: true, shiftKey: true }))).toBe(true);
    expect(matchesShortcut("bold", k("b", { metaKey: true, shiftKey: true }))).toBe(false);
  });
});
