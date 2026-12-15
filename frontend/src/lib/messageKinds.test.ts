import { describe, expect, it, vi } from "vitest";
import {
  ASSISTANT_SENDER,
  hasPluginRows,
  isPluginKind,
  messageKindSender,
  opensTurn,
  registerMessageKind,
  senderOf,
} from "./messageKinds";

const Orb = () => null;

describe("message kinds", () => {
  it("names core's step automation prompts", () => {
    expect(senderOf({ role: "user", kind: "step_automation" })?.label).toBe("Step-by-step automation");
  });

  it("names a registered plugin kind on user and assistant rows, with its icon", () => {
    registerMessageKind("test.voice", { label: "Voice", icon: Orb });
    expect(senderOf({ role: "user", kind: "test.voice" })).toEqual({ label: "Voice", icon: Orb });
    expect(senderOf({ role: "assistant", kind: "test.voice" })?.label).toBe("Voice");
  });

  it("ignores a kind that isn't namespaced, so core's rows keep their labels", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    registerMessageKind("wakeup", { label: "Hijacked" });
    registerMessageKind("step_automation", { label: "Hijacked" });
    registerMessageKind("My.Voice", { label: "Typo" });
    expect(messageKindSender("wakeup")).toBeUndefined();
    expect(messageKindSender("My.Voice")).toBeUndefined();
    expect(messageKindSender("step_automation")?.label).toBe("Step-by-step automation");
    expect(warn).toHaveBeenCalledTimes(3);
    warn.mockRestore();
  });

  it("replaces a kind registered again", () => {
    registerMessageKind("test.again", { label: "First" });
    registerMessageKind("test.again", { label: "Second" });
    expect(messageKindSender("test.again")?.label).toBe("Second");
  });

  it("leaves plain and unknown rows to their role's label", () => {
    expect(senderOf({ role: "assistant", kind: null })).toBeUndefined();
    expect(senderOf({ role: "user", kind: "unknown.kind" })).toBeUndefined();
    expect(messageKindSender(undefined)).toBeUndefined();
  });

  it("names the assistant's own turns only once a plugin speaks", () => {
    const rows = [
      { role: "user" as const, kind: "test.voice" },
      { role: "assistant" as const, kind: null },
    ];
    expect(hasPluginRows(rows)).toBe(true);
    expect(hasPluginRows([{ role: "user", kind: "step_automation" }])).toBe(false);
    expect(senderOf({ role: "assistant", kind: null }, true)).toBe(ASSISTANT_SENDER);
    expect(senderOf({ role: "user", kind: null }, true)).toBeUndefined();
    expect(senderOf({ role: "assistant", kind: "compaction" }, true)).toBeUndefined();
  });

  it("tells a plugin's namespaced kinds from core's", () => {
    expect(isPluginKind("jarvis.voice")).toBe(true);
    expect(isPluginKind("compaction")).toBe(false);
    expect(isPluginKind(null)).toBe(false);
  });

  it("opens a turn on plain, step and plugin prompts only", () => {
    expect(opensTurn({ role: "user", kind: null })).toBe(true);
    expect(opensTurn({ role: "user", kind: "step_user_request" })).toBe(true);
    expect(opensTurn({ role: "user", kind: "jarvis.voice" })).toBe(true);
    expect(opensTurn({ role: "user", kind: "wakeup" })).toBe(false);
    expect(opensTurn({ role: "assistant", kind: null })).toBe(false);
  });
});
