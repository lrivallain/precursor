import { describe, expect, it } from "vitest";
import { diskChange, filesMayHaveChanged, settleCheck, turnActivity } from "./diskSync";
import type { Message } from "./types";

function toolRow(pending: boolean): Message {
  return {
    id: 1,
    role: "tool",
    content: pending ? "" : "ok",
    tool_calls: JSON.stringify({ tool_call_id: "c1", name: "write_workspace_file", pending }),
    created_at: "2026-12-24T00:00:00Z",
  } as Message;
}

describe("diskChange", () => {
  it("does nothing while the disk holds the saved text", () => {
    expect(diskChange("a", "a", "a")).toBe("none");
    expect(diskChange("a", "a", "edited")).toBe("none");
  });

  it("reloads a file without unsaved edits", () => {
    expect(diskChange("new", "old", "old")).toBe("reload");
  });

  it("keeps unsaved edits that differ from the disk", () => {
    expect(diskChange("new", "old", "mine")).toBe("conflict");
  });

  it("adopts the disk when it matches the unsaved edits", () => {
    expect(diskChange("same", "old", "same")).toBe("adopt");
  });
});

describe("turnActivity", () => {
  it("counts only the tool calls that returned", () => {
    const messages = [toolRow(false), toolRow(true), { ...toolRow(false), role: "assistant" } as Message];
    expect(turnActivity(true, messages)).toEqual({ streaming: true, settledTools: 1 });
  });
});

describe("filesMayHaveChanged", () => {
  it("fires when a tool call returns", () => {
    expect(
      filesMayHaveChanged({ streaming: true, settledTools: 0 }, { streaming: true, settledTools: 1 }),
    ).toBe(true);
  });

  it("fires when the turn ends", () => {
    expect(
      filesMayHaveChanged({ streaming: true, settledTools: 2 }, { streaming: false, settledTools: 0 }),
    ).toBe(true);
  });

  it("stays quiet on streamed text and when a turn starts", () => {
    expect(
      filesMayHaveChanged({ streaming: true, settledTools: 1 }, { streaming: true, settledTools: 1 }),
    ).toBe(false);
    expect(
      filesMayHaveChanged({ streaming: false, settledTools: 0 }, { streaming: true, settledTools: 0 }),
    ).toBe(false);
  });
});

describe("turnActivity cache", () => {
  it("follows a row replaced when its call returns", () => {
    const pending = toolRow(true);
    expect(turnActivity(true, [pending]).settledTools).toBe(0);
    expect(turnActivity(true, [pending]).settledTools).toBe(0);
    expect(turnActivity(true, [toolRow(false)]).settledTools).toBe(1);
  });
});

describe("settleCheck", () => {
  const idle = { path: "a.md", content: "old", savedContent: "old", busy: false };

  it("retries a read that met a save still finishing", () => {
    // The discussion wrote "new" and its turn ended while save() awaited the status.
    expect(settleCheck({ path: "a.md", savedContent: "old" }, { ...idle, busy: true }, "new")).toBe("retry");
  });

  it("retries a read that predates a save that finished meanwhile", () => {
    const saved = { ...idle, content: "mine", savedContent: "mine" };
    expect(settleCheck({ path: "a.md", savedContent: "old" }, saved, "new")).toBe("retry");
  });

  it("drops a read once another file is open", () => {
    expect(settleCheck({ path: "a.md", savedContent: "old" }, { ...idle, path: "b.md" }, "new")).toBe("drop");
  });

  it("decides on the disk text once the file is idle", () => {
    expect(settleCheck({ path: "a.md", savedContent: "old" }, idle, "new")).toBe("reload");
    expect(settleCheck({ path: "a.md", savedContent: "old" }, { ...idle, content: "mine" }, "new")).toBe(
      "conflict",
    );
  });
});
