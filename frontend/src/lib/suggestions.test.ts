import { describe, expect, it } from "vitest";
import { offeredSuggestions } from "./suggestions";

const answer = { role: "assistant", suggestions: ["a", "b"] };

describe("offeredSuggestions", () => {
  it("offers the last answer's suggestions", () => {
    expect(offeredSuggestions([{ role: "user" }, answer], false)).toEqual(["a", "b"]);
  });

  it("offers nothing while busy or when the last message isn't an answer", () => {
    expect(offeredSuggestions([answer], true)).toEqual([]);
    expect(offeredSuggestions([answer, { role: "user" }], false)).toEqual([]);
    expect(offeredSuggestions([], false)).toEqual([]);
  });
});
