import { describe, expect, it, vi } from "vitest";
import { ComposerDraftStore } from "./composerDraftStore";
import { deleteOrphans, removeDraftAttachment, uploadDraftFiles } from "./draftUploads";
import type { Attachment } from "./types";

const png = (name: string) => new File(["x"], name, { type: "image/png" });

describe("draftUploads", () => {
  it("shows the upload in progress, then the attachment, in the shared draft", async () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    let resolve!: (a: Attachment) => void;
    const upload = vi.fn(() => new Promise<Attachment>((r) => (resolve = r)));
    const done = uploadDraftFiles(store, "chat:1", [png("a.png")], { upload, remove: vi.fn() });
    expect(store.draft("chat:1").uploading).toBe(1);
    resolve({ id: 5 } as Attachment);
    await done;
    expect(store.draft("chat:1").uploading).toBe(0);
    expect(store.draft("chat:1").attachments.map((a) => a.id)).toEqual([5]);
  });

  it("deletes an upload that lands after the last copy left", async () => {
    const store = new ComposerDraftStore();
    const release = store.retain("chat:1");
    let resolve!: (a: Attachment) => void;
    const remove = vi.fn(() => Promise.resolve());
    const done = uploadDraftFiles(store, "chat:1", [png("a.png")], {
      upload: () => new Promise<Attachment>((r) => (resolve = r)),
      remove,
    });
    release();
    resolve({ id: 6 } as Attachment);
    await done;
    expect(remove).toHaveBeenCalledWith(6);
  });

  it("deletes an upload from a closed draft, not adding it to the reopened one", async () => {
    const store = new ComposerDraftStore();
    const release = store.retain("chat:1");
    // Uploads of a batch run one after another; keep each one's resolvers by file name.
    const pending = new Map<string, { resolve: (a: Attachment) => void; reject: (e: Error) => void }>();
    const upload = (file: File) => new Promise<Attachment>((resolve, reject) => pending.set(file.name, { resolve, reject }));
    const remove = vi.fn(() => Promise.resolve());
    const old = uploadDraftFiles(store, "chat:1", [png("old-a.png"), png("old-b.png")], { upload, remove });
    release(); // the last copy closes mid-upload
    store.retain("chat:1"); // and the conversation opens again
    const fresh = uploadDraftFiles(store, "chat:1", [png("new.png")], { upload, remove });
    expect(store.draft("chat:1").uploading).toBe(1);
    pending.get("old-a.png")!.resolve({ id: 11 } as Attachment);
    await vi.waitFor(() => expect(pending.has("old-b.png")).toBe(true));
    expect(remove).toHaveBeenCalledWith(11);
    expect(store.draft("chat:1").uploading).toBe(1);
    pending.get("old-b.png")!.reject(new Error("old batch failed"));
    await old;
    pending.get("new.png")!.resolve({ id: 13 } as Attachment);
    await fresh;
    expect(store.draft("chat:1").attachments.map((a) => a.id)).toEqual([13]);
    expect(store.draft("chat:1").uploading).toBe(0);
    expect(store.draft("chat:1").error).toBeNull();
  });

  it("reports an upload error to every copy", async () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    await uploadDraftFiles(store, "chat:1", [png("a.png")], {
      upload: () => Promise.reject(new Error("too big")),
      remove: vi.fn(),
    });
    expect(store.draft("chat:1").error).toBe("too big");
  });

  it("removes an attachment from the draft and the server", async () => {
    const store = new ComposerDraftStore();
    store.retain("chat:1");
    store.addAttachment("chat:1", { id: 4 } as Attachment);
    const remove = vi.fn(() => Promise.reject(new Error("gone")));
    await removeDraftAttachment(store, "chat:1", 4, remove);
    expect(remove).toHaveBeenCalledWith(4);
    expect(store.draft("chat:1").attachments).toEqual([]);
  });

  it("deletes every orphan", () => {
    const remove = vi.fn(() => Promise.resolve());
    deleteOrphans([{ id: 1 }, { id: 2 }] as Attachment[], remove);
    expect(remove.mock.calls).toEqual([[1], [2]]);
  });
});
