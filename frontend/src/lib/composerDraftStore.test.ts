import { describe, expect, it, vi } from "vitest";
import { ComposerDraftStore, EMPTY_DRAFT, leasedTextSetter } from "./composerDraftStore";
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
    // Each copy reads its own snapshot when notified, as useComposerDraft does.
    const seen: { left: string[]; right: string[] } = { left: [], right: [] };
    const read = (side: "left" | "right") => () => {
      const d = store.draft("chat:1");
      seen[side].push(`${d.text}|${d.attachments.length}`);
    };
    store.subscribe(read("left"));
    store.subscribe(read("right"));
    store.setText("chat:1", "");
    expect(store.takeAttachments("chat:1").map((a) => a.id)).toEqual([7]);
    expect(seen.left.at(-1)).toBe("|0");
    expect(seen.right.at(-1)).toBe("|0");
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
    store.startUpload("chat:1").settle();
    store.setError("chat:1", "late");
    store.setText("chat:1", "a late dictation chunk");
    expect(store.draft("chat:1")).toBe(EMPTY_DRAFT);
  });

  it("leaves no stale text when nothing holds the key", () => {
    const store = new ComposerDraftStore();
    store.setText("chat:2", "orphan");
    store.retain("chat:2");
    expect(store.draft("chat:2").text).toBe("");
  });

  it("counts uploads in progress for every copy, each settled once", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    const a = store.startUpload("chat:1").settle;
    const b = store.startUpload("chat:1").settle;
    expect(store.draft("chat:1").uploading).toBe(2);
    a();
    a();
    expect(store.draft("chat:1").uploading).toBe(1);
    b();
    expect(store.draft("chat:1").uploading).toBe(0);
  });

  it("keeps a remounted copy's uploads when the old copy's settle", () => {
    const store = new ComposerDraftStore();
    const release = store.retain("chat:1");
    const oldUpload = store.startUpload("chat:1").settle;
    release();
    store.retain("chat:1");
    const newUpload = store.startUpload("chat:1").settle;
    oldUpload();
    expect(store.draft("chat:1").uploading).toBe(1);
    newUpload();
    expect(store.draft("chat:1").uploading).toBe(0);
  });

});

describe("ComposerDraftStore sends and late writes", () => {
  it("aborts a send whose draft was closed and reopened during the flush", async () => {
    const store = new ComposerDraftStore();
    const release = store.retain("chat:1");
    store.setText("chat:1", "old prompt");
    let finish!: (ok: boolean) => void;
    const sending = store.sameDraftAfter("chat:1", () => new Promise<boolean>((r) => (finish = r)));
    release(); // the last copy closes mid-flush
    store.retain("chat:1"); // the conversation opens again
    store.setText("chat:1", "new draft");
    store.addAttachment("chat:1", att(21));
    finish(true);
    expect(await sending).toBe(false);
    // The resumed send leaves the fresh draft alone.
    expect(store.draft("chat:1").text).toBe("new draft");
    expect(store.draft("chat:1").attachments.map((a) => a.id)).toEqual([21]);
  });

  it("lets a send go on when the draft stayed open and the flush worked", async () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    expect(await store.sameDraftAfter("chat:1", () => Promise.resolve(true))).toBe(true);
    expect(await store.sameDraftAfter("chat:1", () => Promise.resolve(false))).toBe(false);
  });

  it("ignores a closed copy's late write while another copy shows the draft", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.retain("chat:1");
    const leftLease = { live: true };
    const left = leasedTextSetter(store, "chat:1", leftLease);
    const right = leasedTextSetter(store, "chat:1", { live: true });
    right("kept by the right pane");
    leftLease.live = false; // the left pane closes with a refine in flight
    left("refined text from the closed pane");
    expect(store.draft("chat:1").text).toBe("kept by the right pane");
  });

  it("clears a send in the surviving copy when the sending pane closed during the flush", async () => {
    const store = new ComposerDraftStore();
    const releaseSender = store.retain("chat:1");
    store.retain("chat:1"); // the other pane stays open
    const senderLease = { live: true };
    leasedTextSetter(store, "chat:1", senderLease)("the prompt");
    store.addAttachment("chat:1", att(31));
    let finish!: (ok: boolean) => void;
    const sending = store.sameDraftAfter("chat:1", () => new Promise<boolean>((r) => (finish = r)));
    senderLease.live = false; // the sending pane closes mid-flush
    releaseSender();
    finish(true);
    expect(await sending).toBe(true); // same draft: the send goes on
    leasedTextSetter(store, "chat:1", senderLease)(""); // its own setter can't clear any more
    expect(store.draft("chat:1").text).toBe("the prompt");
    expect(store.takeSent("chat:1", { attachments: true }).map((a) => a.id)).toEqual([31]);
    expect(store.draft("chat:1").text).toBe("");
    expect(store.draft("chat:1").attachments).toEqual([]);
  });

  it("keeps the attachments when a handled command is sent", () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.setText("chat:1", "/notes");
    store.addAttachment("chat:1", att(32));
    expect(store.takeSent("chat:1", { attachments: false })).toEqual([]);
    expect(store.draft("chat:1").text).toBe("");
    expect(store.draft("chat:1").attachments.map((a) => a.id)).toEqual([32]);
  });
});

