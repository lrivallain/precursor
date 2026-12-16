import { describe, expect, it, vi } from "vitest";
import { joinSaveErrors, namedSaveError, PluginDrafts, type PutPluginSettings } from "./pluginDrafts";

function store(put: PutPluginSettings = vi.fn(async () => ({}))) {
  return new PluginDrafts(put);
}

describe("PluginDrafts dirty state", () => {
  it("is clean once loaded and dirty after an edit", () => {
    const drafts = store();
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    expect(drafts.anyDirty()).toBe(false);
    drafts.edit("jarvis", { voice: "echo" });
    expect(drafts.anyDirty()).toBe(true);
  });

  it("is clean again when the edit is undone", () => {
    const drafts = store();
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    drafts.edit("jarvis", { voice: "echo" });
    drafts.edit("jarvis", { voice: "alloy" });
    expect(drafts.anyDirty()).toBe(false);
  });

  it("keeps a held draft over a later load (switching tabs and back)", () => {
    const drafts = store();
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    drafts.edit("jarvis", { voice: "echo" });
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    expect(drafts.get("jarvis")?.value).toEqual({ voice: "echo" });
  });
});

describe("PluginDrafts.saveAll", () => {
  it("sends only the changed drafts and marks them saved", async () => {
    const put = vi.fn(async () => ({}));
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    drafts.adopt("b", "B", { y: 1 });
    drafts.edit("b", { y: 2 });
    expect(await drafts.saveAll()).toEqual([]);
    expect(put).toHaveBeenCalledExactlyOnceWith("b", { y: 2 });
    expect(drafts.anyDirty()).toBe(false);
  });

  it("names a failure after its page and keeps the draft dirty", async () => {
    const drafts = store(async () => {
      throw new Error("boom");
    });
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    drafts.edit("jarvis", { voice: "echo" });
    expect(await drafts.saveAll()).toEqual(["Jarvis: boom"]);
    expect(drafts.anyDirty()).toBe(true);
    // The footer shows it; the page's own error line stays for its own saves.
    expect(drafts.get("jarvis")?.error).toBeNull();
  });

  it("keeps an edit made while the save was in flight", async () => {
    let finish: () => void = () => {};
    const drafts = store(() => new Promise<void>((resolve) => (finish = resolve)));
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const saving = drafts.saveAll();
    expect(drafts.get("a")?.saving).toBe(true);
    drafts.edit("a", { x: 3 });
    finish();
    await saving;
    expect(drafts.get("a")?.saving).toBe(false);
    expect(drafts.anyDirty()).toBe(true);
  });
});

describe("PluginDrafts.saveOne", () => {
  it("reports its error on the draft, as the page's own Save did", async () => {
    const drafts = store(async () => {
      throw new Error("nope");
    });
    drafts.adopt("a", "A", { x: 1 });
    await drafts.saveOne("a");
    expect(drafts.get("a")?.error).toBe("nope");
  });
});

describe("save errors", () => {
  it("names a plugin's error after its page", () => {
    expect(namedSaveError("Jarvis", "Failed to save settings")).toBe("Jarvis: Failed to save settings");
  });

  it("puts core's error first, one per line", () => {
    expect(joinSaveErrors("core failed", ["Jarvis: boom"])).toBe("core failed\nJarvis: boom");
    expect(joinSaveErrors(null, ["Jarvis: boom"])).toBe("Jarvis: boom");
  });

  it("is null when everything saved", () => {
    expect(joinSaveErrors(null, [])).toBeNull();
  });
});
