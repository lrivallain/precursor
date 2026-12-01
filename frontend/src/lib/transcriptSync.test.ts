import { describe, expect, it, vi } from "vitest";
import type { ContainerApi } from "./api";
import { onTranscriptChanged, withTranscriptSync } from "./transcriptSync";

describe("withTranscriptSync", () => {
  it("tells the other copies after a mutation succeeds, never after a failure", async () => {
    const seen: [string, string | null][] = [];
    const off = onTranscriptChanged((key, origin) => seen.push([key, origin]));
    const api = {
      deleteMessage: vi.fn().mockResolvedValue(undefined),
      editMessage: vi.fn().mockRejectedValue(new Error("no")),
      clearMessages: vi.fn(),
      rewind: vi.fn(),
      compact: vi.fn(),
      listMessages: vi.fn(),
    } as unknown as ContainerApi;
    const synced = withTranscriptSync(api, "chat:1", "tab-a");
    await synced.deleteMessage(3);
    await expect(synced.editMessage(3, "x")).rejects.toThrow();
    await synced.listMessages();
    off();
    expect(seen).toEqual([["chat:1", "tab-a"]]);
  });
});
