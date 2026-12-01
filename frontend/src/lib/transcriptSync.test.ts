import { describe, expect, it, vi } from "vitest";
import type { ContainerApi } from "./api";
import { onSiblingChange, onTranscriptChanged, transcriptChanged, withTranscriptSync } from "./transcriptSync";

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

describe("onSiblingChange", () => {
  it("refetches the other copies in place, never the copy that made the change", () => {
    const left = vi.fn();
    const right = vi.fn();
    const offLeft = onSiblingChange("chat:1", "tab-left", left);
    const offRight = onSiblingChange("chat:1", "tab-right", right);
    // A reply deleted on the left: only the right copy refetches (its panel
    // is not remounted, so its draft and pending undo are left alone).
    transcriptChanged("chat:1", "tab-left");
    transcriptChanged("chat:2", "tab-left");
    expect(left).not.toHaveBeenCalled();
    expect(right).toHaveBeenCalledTimes(1);
    // A clear from outside a tab (a settings panel) refetches every copy.
    transcriptChanged("chat:1", null);
    expect(left).toHaveBeenCalledTimes(1);
    offLeft();
    offRight();
  });
});

