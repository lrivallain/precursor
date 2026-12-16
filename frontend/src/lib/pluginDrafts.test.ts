import { describe, expect, it, vi } from "vitest";
import { joinSaveErrors, namedSaveError, needsLoad, PluginDrafts, type PutPluginSettings } from "./pluginDrafts";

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

describe("PluginDrafts after a failed load", () => {
  it("holds the defaults as clean, so the footer's Save doesn't write them", () => {
    const drafts = store();
    drafts.adopt("a", "A", { x: 0 }, "Failed to load settings");
    expect(drafts.get("a")?.error).toBe("Failed to load settings");
    expect(drafts.anyDirty()).toBe(false);
  });

  it("loads again on the next visit while untouched", () => {
    const drafts = store();
    drafts.adopt("a", "A", { x: 0 }, "Failed to load settings");
    expect(needsLoad(drafts.get("a"))).toBe(true);
    drafts.adopt("a", "A", { x: 5 });
    expect(drafts.get("a")).toMatchObject({ value: { x: 5 }, error: null, loaded: true });
    expect(needsLoad(drafts.get("a"))).toBe(false);
  });

  it("keeps the user's edits over a later load", () => {
    const drafts = store();
    drafts.adopt("a", "A", { x: 0 }, "Failed to load settings");
    drafts.edit("a", { x: 1 });
    expect(needsLoad(drafts.get("a"))).toBe(false);
    drafts.adopt("a", "A", { x: 5 });
    expect(drafts.get("a")?.value).toEqual({ x: 1 });
  });
});

describe("PluginDrafts.saveAll", () => {
  it("names a failure after the page's current label", async () => {
    const drafts = store(async () => {
      throw new Error("boom");
    });
    drafts.adopt("a", "Old name", { x: 1 });
    drafts.edit("a", { x: 2 }, "New name");
    expect(await drafts.saveAll()).toEqual(["New name: boom"]);
  });

  it("saves the others when one fails, and clears an earlier error on success", async () => {
    const put = vi.fn(async (id: string) => {
      if (id === "bad") throw new Error("boom");
    });
    const drafts = store(put);
    drafts.adopt("good", "Good", { x: 1 });
    drafts.adopt("bad", "Bad", { x: 1 });
    drafts.edit("good", { x: 2 });
    drafts.edit("bad", { x: 2 });
    put.mockRejectedValueOnce(new Error("first"));
    await drafts.saveOne("good");
    expect(drafts.get("good")?.error).toBe("first");
    expect(await drafts.saveAll()).toEqual(["Bad: boom"]);
    expect(drafts.get("good")).toMatchObject({ error: null, saved: JSON.stringify({ x: 2 }) });
    expect(drafts.anyDirty()).toBe(true);
  });

  it("waits for the page's own save, then sends only a newer edit", async () => {
    const finishers: Array<() => void> = [];
    const put = vi.fn(() => new Promise<void>((resolve) => finishers.push(resolve)));
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const own = drafts.saveOne("a");
    drafts.edit("a", { x: 3 });
    const footer = drafts.saveAll();
    expect(put).toHaveBeenCalledOnce();
    finishers[0]();
    await own;
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put).toHaveBeenLastCalledWith("a", { x: 3 });
    finishers[1]();
    expect(await footer).toEqual([]);
    expect(drafts.anyDirty()).toBe(false);
  });

  it("sends nothing more when the page's own save covered the edit", async () => {
    let finish: () => void = () => {};
    const put = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const own = drafts.saveOne("a");
    const footer = drafts.saveAll();
    finish();
    await own;
    expect(await footer).toEqual([]);
    expect(put).toHaveBeenCalledOnce();
  });

  it("counts a draft rebuilt after a failed load as loaded once saved", async () => {
    const drafts = store();
    drafts.adopt("a", "A", { x: 0 }, "Failed to load settings");
    drafts.edit("a", { x: 1 });
    await drafts.saveAll();
    expect(needsLoad(drafts.get("a"))).toBe(false);
  });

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
    drafts.edit("a", { x: 2 });
    await drafts.saveOne("a");
    expect(drafts.get("a")?.error).toBe("nope");
  });

  it("sends nothing for a draft with no change", async () => {
    const put = vi.fn(async () => ({}));
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    await drafts.saveOne("a");
    expect(put).not.toHaveBeenCalled();
  });
});

describe("PluginDrafts with saves overlapping", () => {
  function deferredPut() {
    const finishers: Array<() => void> = [];
    const put = vi.fn((_id: string, _values: Record<string, unknown>) => new Promise<void>((resolve) => finishers.push(resolve)));
    return { put, finish: (i: number) => finishers[i]() };
  }

  it("saves a value reverted while the page's save was in flight", async () => {
    const { put, finish } = deferredPut();
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const own = drafts.saveOne("a");
    drafts.edit("a", { x: 1 });
    const footer = drafts.saveAll();
    finish(0);
    await own;
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put).toHaveBeenLastCalledWith("a", { x: 1 });
    finish(1);
    expect(await footer).toEqual([]);
    expect(drafts.anyDirty()).toBe(false);
  });

  it("queues the page's save behind the footer's, so the newer value lands last", async () => {
    const { put, finish } = deferredPut();
    const drafts = store(put);
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const footer = drafts.saveAll();
    drafts.edit("a", { x: 3 });
    const own = drafts.saveOne("a");
    expect(put).toHaveBeenCalledOnce();
    finish(0);
    await footer;
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put).toHaveBeenLastCalledWith("a", { x: 3 });
    expect(drafts.get("a")?.saving).toBe(true);
    finish(1);
    await own;
    await vi.waitFor(() => expect(drafts.get("a")?.saving).toBe(false));
    expect(drafts.anyDirty()).toBe(false);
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

describe("PluginDrafts.discardPage (a settings page that failed, #672)", () => {
  it("drops an edited draft the page used, so the panel is clean again", () => {
    const drafts = store();
    drafts.use("jarvis", "jarvis");
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    drafts.edit("jarvis", { voice: "echo" });
    drafts.discardPage("jarvis");
    expect(drafts.get("jarvis")).toBeUndefined();
    expect(drafts.anyDirty()).toBe(false);
    expect(needsLoad(drafts.get("jarvis"))).toBe(true);
  });

  it("follows the plugin id the page used, not its own id", () => {
    const drafts = store();
    drafts.use("foo-advanced", "foo");
    drafts.adopt("foo", "Advanced", { x: 1 });
    drafts.adopt("other", "Other", { y: 1 });
    drafts.edit("foo", { x: 2 });
    drafts.edit("other", { y: 2 });
    drafts.discardPage("foo-advanced");
    expect(drafts.get("foo")).toBeUndefined();
    expect(drafts.get("other")?.value).toEqual({ y: 2 });
  });

  it("leaves the footer's Save nothing to write for it", async () => {
    const put = vi.fn(async () => ({}));
    const drafts = store(put);
    drafts.use("jarvis", "jarvis");
    drafts.adopt("jarvis", "Jarvis", { voice: "alloy" });
    drafts.edit("jarvis", { voice: "echo" });
    drafts.discardPage("jarvis");
    expect(await drafts.saveAll()).toEqual([]);
    expect(put).not.toHaveBeenCalled();
  });

  it("notifies only when it dropped a draft", () => {
    const drafts = store();
    drafts.use("a", "a");
    drafts.adopt("a", "A", { x: 1 });
    const listener = vi.fn();
    drafts.subscribe(listener);
    drafts.discardPage("unknown");
    expect(listener).not.toHaveBeenCalled();
    drafts.discardPage("a");
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it("doesn't let a save in flight mark a draft loaded since as saved", async () => {
    let finish: () => void = () => {};
    const put = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    const drafts = store(put);
    drafts.use("a", "a");
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const saving = drafts.saveAll();
    drafts.discardPage("a");
    drafts.adopt("a", "A", { x: 1 }); // reloaded before the PUT returned
    drafts.edit("a", { x: 3 });
    finish();
    await saving;
    expect(drafts.get("a")?.saved).toBe(JSON.stringify({ x: 1 }));
    expect(drafts.anyDirty()).toBe(true);
  });

  it("skips a save queued before the discard, so a reloaded draft isn't written unasked", async () => {
    const finishes: Array<() => void> = [];
    const put = vi.fn(() => new Promise<void>((resolve) => finishes.push(resolve)));
    const drafts = store(put);
    drafts.use("a", "a");
    drafts.adopt("a", "A", { x: 1 });
    drafts.edit("a", { x: 2 });
    const first = drafts.saveAll();
    drafts.edit("a", { x: 3 });
    const queued = drafts.saveOne("a"); // waits behind the first PUT
    drafts.discardPage("a");
    drafts.adopt("a", "A", { x: 1 }); // reopened before either save ran out
    drafts.edit("a", { x: 4 });
    finishes[0]();
    await Promise.all([first, queued]);
    expect(put).toHaveBeenCalledTimes(1);
    expect(drafts.get("a")?.value).toEqual({ x: 4 });
    expect(drafts.anyDirty()).toBe(true);
  });
});
