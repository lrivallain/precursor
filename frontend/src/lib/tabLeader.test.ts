import { describe, expect, it } from "vitest";
import { LEADER_TIMEOUT_MS, leaderAction, leaderStep, type LeaderKey } from "./tabLeader";

function k(key: string, init: Partial<LeaderKey> = {}): LeaderKey {
  return { key, code: "", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...init };
}

describe("leaderStep", () => {
  it("arms on a bare t and passes other keys", () => {
    expect(leaderStep(null, k("t"), 0)).toEqual({ type: "arm" });
    expect(leaderStep(null, k("n"), 0)).toEqual({ type: "pass" });
    expect(leaderStep(null, k("T", { shiftKey: true }), 0)).toEqual({ type: "pass" });
    expect(leaderStep(null, k("t", { metaKey: true }), 0)).toEqual({ type: "pass" });
    expect(leaderStep(null, k("t", { altKey: true }), 0)).toEqual({ type: "pass" });
  });

  it("maps the key after t to an action", () => {
    expect(leaderStep(0, k("n"), 100)).toEqual({ type: "action", action: { kind: "new" } });
    expect(leaderStep(0, k("w"), 100)).toEqual({ type: "action", action: { kind: "close" } });
    expect(leaderStep(0, k("u"), 100)).toEqual({ type: "action", action: { kind: "reopen" } });
    expect(leaderStep(0, k("s"), 100)).toEqual({ type: "action", action: { kind: "split" } });
    expect(leaderStep(0, k("ArrowLeft"), 100)).toEqual({ type: "action", action: { kind: "focus", delta: -1 } });
    expect(leaderStep(0, k("ArrowRight"), 100)).toEqual({ type: "action", action: { kind: "focus", delta: 1 } });
    expect(leaderStep(0, k("ArrowLeft", { shiftKey: true }), 100)).toEqual({ type: "action", action: { kind: "move", delta: -1 } });
    expect(leaderStep(0, k("ArrowRight", { shiftKey: true }), 100)).toEqual({ type: "action", action: { kind: "move", delta: 1 } });
    expect(leaderStep(0, k("t"), 100)).toEqual({ type: "action", action: { kind: "pick" } });
    expect(leaderStep(0, k("]"), 100)).toEqual({ type: "action", action: { kind: "cycle", delta: 1 } });
    expect(leaderStep(0, k("["), 100)).toEqual({ type: "action", action: { kind: "cycle", delta: -1 } });
    expect(leaderStep(0, k("3"), 100)).toEqual({ type: "action", action: { kind: "goto", n: 3 } });
  });

  it("ignores a modifier pressed on its own while armed", () => {
    expect(leaderStep(0, k("Shift", { shiftKey: true }), 100)).toEqual({ type: "pass" });
  });

  it("cancels on Escape (consumed), an unknown key (passed on) or a timeout", () => {
    expect(leaderStep(0, k("Escape"), 100)).toEqual({ type: "cancel", consume: true });
    expect(leaderStep(0, k("x"), 100)).toEqual({ type: "cancel", consume: false });
    expect(leaderStep(0, k("n"), LEADER_TIMEOUT_MS + 1)).toEqual({ type: "cancel", consume: false });
    expect(leaderStep(0, k("t"), LEADER_TIMEOUT_MS + 1)).toEqual({ type: "arm" });
  });
});

describe("leaderAction", () => {
  it("prefers the character typed over the key under it", () => {
    // French Mac: ⌥⇧5 types [ on Digit5, ⌥⇧- types ].
    expect(leaderAction(k("[", { altKey: true, shiftKey: true, code: "Digit5" }))).toEqual({ kind: "cycle", delta: -1 });
    expect(leaderAction(k("]", { altKey: true, shiftKey: true, code: "Minus" }))).toEqual({ kind: "cycle", delta: 1 });
  });

  it("reads the Latin key under a non-Latin character", () => {
    // Russian: t types "е" on KeyT, n types "т" on KeyN, [ types "х" on BracketLeft.
    expect(leaderStep(null, k("е", { code: "KeyT" }), 0)).toEqual({ type: "arm" });
    expect(leaderAction(k("т", { code: "KeyN" }))).toEqual({ kind: "new" });
    expect(leaderAction(k("х", { code: "BracketLeft" }))).toEqual({ kind: "cycle", delta: -1 });
    // AZERTY: the character typed wins over the key under it (w is on KeyZ).
    expect(leaderAction(k("w", { code: "KeyZ" }))).toEqual({ kind: "close" });
    expect(leaderAction(k("z", { code: "KeyW" }))).toBeNull();
  });

  it("reads digits from code when the layout types them with Shift", () => {
    expect(leaderAction(k("&", { code: "Digit1" }))).toEqual({ kind: "goto", n: 1 });
    expect(leaderAction(k("%", { code: "Digit5", shiftKey: true }))).toEqual({ kind: "goto", n: 5 });
  });

  it("accepts AltGr for brackets but not ⌘ or Ctrl", () => {
    // QWERTZ on Windows: AltGr+8 and AltGr+9 type [ and ] (AltGr reads as Ctrl+Alt).
    expect(leaderAction(k("[", { ctrlKey: true, altKey: true, code: "Digit8" }))).toEqual({ kind: "cycle", delta: -1 });
    expect(leaderAction(k("]", { ctrlKey: true, altKey: true, code: "Digit9" }))).toEqual({ kind: "cycle", delta: 1 });
    expect(leaderAction(k("n", { metaKey: true }))).toBeNull();
    expect(leaderAction(k("n", { ctrlKey: true }))).toBeNull();
    expect(leaderAction(k("0", { code: "Digit0" }))).toBeNull();
  });
});
