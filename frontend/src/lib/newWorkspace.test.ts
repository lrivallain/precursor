import { describe, expect, it } from "vitest";
import { folderName, removeWorkspaceMessage } from "./newWorkspace";

describe("folderName", () => {
  it("takes the last segment of a path", () => {
    expect(folderName("/Users/me/notes")).toBe("notes");
    expect(folderName("~/Documents/notes/")).toBe("notes");
    expect(folderName("C:\\work\\handbook")).toBe("handbook");
  });

  it("is empty for a bare root or home", () => {
    expect(folderName("")).toBe("");
    expect(folderName("/")).toBe("");
    expect(folderName("~")).toBe("");
  });
});

describe("removeWorkspaceMessage", () => {
  it("says an attached folder stays on disk", () => {
    const msg = removeWorkspaceMessage({ name: "Notes", kind: "git", path: "/srv/notes" });
    expect(msg).toContain("stay on disk");
    expect(msg).toContain("/srv/notes");
  });

  it("says Precursor's own folders are deleted", () => {
    expect(removeWorkspaceMessage({ name: "A", kind: "local" })).toContain("deletes the local folder");
    expect(removeWorkspaceMessage({ name: "B", kind: "git", path: null })).toContain("working copy");
  });
});
