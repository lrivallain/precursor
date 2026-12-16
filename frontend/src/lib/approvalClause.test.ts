import { describe, expect, it } from "vitest";
import { defaultClause } from "./approvalClause";

const call = (raw_tool: string, args: unknown, server = "precursor") => ({
  server,
  raw_tool,
  arguments: JSON.stringify(args),
});

describe("defaultClause", () => {
  it("limits a path argument to its folder, or to the exact path at the root", () => {
    expect(defaultClause(call("write_workspace_file", { path: "notes/a/b.md" }))).toEqual({
      arg: "path",
      op: "under",
      value: "notes/a",
    });
    expect(defaultClause(call("write_workspace_file", { path: "b.md" }))).toEqual({
      arg: "path",
      op: "equals",
      value: "b.md",
    });
  });

  it("ties a canvas write to the conversation it aims at, lower-cased", () => {
    const id = " 7F6E5D4C-3B2A-4190-8F7E-6D5C4B3A2918 ";
    for (const tool of ["write_canvas", "edit_canvas"]) {
      expect(defaultClause(call(tool, { conversation_id: id, name: "x" }))).toEqual({
        arg: "conversation_id",
        op: "equals",
        value: "7f6e5d4c-3b2a-4190-8f7e-6d5c4b3a2918",
      });
    }
    expect(defaultClause(call("write_canvas", { name: "x" }))).toBeNull();
    // Another server's tool of the same name isn't a canvas write.
    expect(defaultClause(call("write_canvas", { conversation_id: id }, "acme"))).toBeNull();
  });

  it("offers nothing for unparseable or argument-less calls", () => {
    expect(defaultClause({ server: "acme", raw_tool: "x", arguments: "{oops" })).toBeNull();
    expect(defaultClause(call("list_topics", {}))).toBeNull();
  });
});
