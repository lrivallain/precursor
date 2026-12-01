import { describe, expect, it, vi } from "vitest";
import { ComposerDraftStore, EMPTY_DRAFT } from "./composerDraftStore";
import type { Attachment } from "./types";

const att = (id: number) => ({ id, filename: `f${id}.png` }) as unknown as Attachment;

describe("ComposerDraftStore", () => {
  it("shares the text between two copies and notifies both subscribers", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.retain("chat:1");
    const left = vi.fn();
    const right = vi.fn();
    store.subscribe(left);
    store.subscribe(right);
    store.setText("chat:1", "hel");
    store.setText("chat:1", (d) => `${d}lo`);
    expect(store.draft("chat:1").text).toBe("hello");
    expect(left).toHaveBeenCalledTimes(2);
    expect(right).toHaveBeenCalledTimes(2);
  });

  it("keeps each conversation's draft apart and its reference stable", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.retain("topic:1");
    store.setText("chat:1", "a");
    const other = store.draft("topic:1");
    store.setText("chat:1", "ab");
    expect(store.draft("topic:1")).toBe(other);
    expect(store.draft("topic:1").text).toBe("");
  });

  it("clears the text and attachments in every copy on send", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.retain("chat:1");
    store.setText("chat:1", "look");
    store.addAttachment("chat:1", att(7));
    store.setText("chat:1", "");
    expect(store.takeAttachments("chat:1").map((a) => a.id)).toEqual([7]);
    expect(store.draft("chat:1").text).toBe("");
    expect(store.draft("chat:1").attachments).toEqual([]);
  });

  it("removes an attachment for every copy", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.addAttachment("chat:1", att(1));
    store.addAttachment("chat:1", att(2));
    expect(store.removeAttachment("chat:1", 1)).toBe(true);
    expect(store.removeAttachment("chat:1", 1)).toBe(false);
    expect(store.draft("chat:1").attachments.map((a) => a.id)).toEqual([2]);
  });

  it("hands back unsent attachments only when the last copy leaves", () => {
    const store = new ComposerDraftStore();
    const releaseLeft = store.retain("chat:1");
    const releaseRight = store.retain("chat:1");
    store.setText("chat:1", "draft");
    store.addAttachment("chat:1", att(3));
    expect(releaseLeft()).toEqual([]);
    expect(releaseLeft()).toEqual([]);
    expect(store.copies("chat:1")).toBe(1);
    expect(store.draft("chat:1").text).toBe("draft");
    expect(releaseRight().map((a) => a.id)).toEqual([3]);
    expect(store.copies("chat:1")).toBe(0);
    expect(store.draft("chat:1")).toBe(EMPTY_DRAFT);
  });

  it("drops uploads that land after the last copy left", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1")();
    expect(store.addAttachment("chat:1", att(9))).toBe(false);
    store.trackUploads("chat:1", -1);
    store.setError("chat:1", "late");
    expect(store.draft("chat:1")).toBe(EMPTY_DRAFT);
  });

  it("keeps text written before the copy retains it", () => {
    const store = new ComposerDraftStore();
    store.setText("chat:2", "/agent ");
    store.retain("chat:2");
    expect(store.draft("chat:2").text).toBe("/agent ");
  });

  it("counts uploads in progress for every copy", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.trackUploads("chat:1", 2);
    expect(store.draft("chat:1").uploading).toBe(2);
    store.trackUploads("chat:1", -3);
    expect(store.draft("chat:1").uploading).toBe(0);
  });
});
