import { beforeEach, describe, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({ next: null as null | (() => Promise<void>) }));

vi.mock("./sse", () => ({
  streamChat: () => calls.next?.(),
  streamChatSession: () => calls.next?.(),
  resumeConversation: () => calls.next?.(),
}));

import { convKey, streamStore } from "./streamStore";

function refuse(status: number): void {
  calls.next = () => Promise.reject(Object.assign(new Error("A turn is already running"), { status }));
}

describe("a send the server refuses", () => {
  beforeEach(() => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });

  it("gives a new prompt back to the composer", async () => {
    const key = convKey("chat", 7001);
    refuse(409);
    await streamStore.start(key, "Compare the two reports");
    expect(streamStore.takeUnsent(key)).toBe("Compare the two reports");
  });

  it("keeps a retried prompt out of the composer: it is already stored", async () => {
    const key = convKey("chat", 7002);
    refuse(409);
    await streamStore.retry(key, 12, "Already sent");
    expect(streamStore.takeUnsent(key)).toBe("");
  });

  it("gives nothing back once the server stored the prompt", async () => {
    const key = convKey("topic", 7003);
    calls.next = async () => {
      (streamStore as unknown as { handleEvent: (k: string, e: object) => void }).handleEvent(key, {
        event: "user_message",
        data: JSON.stringify({ id: 5, content: "Stored", attachments: [] }),
      });
      throw new Error("provider failed");
    };
    await streamStore.start(key, "Stored");
    expect(streamStore.takeUnsent(key)).toBe("");
  });
});
