import { describe, expect, it } from "vitest";

import { newDraft, stepHost, stepHostError } from "./workflowDrafts";

describe("stepHost", () => {
  it("sends where a step runs, and nothing for its agent's own place", () => {
    const step = { ...newDraft(), runOn: { satellite: "mac", folder: "/w" } };
    expect(stepHost(step)).toEqual({
      satellite: "mac",
      satellite_folder: "/w",
    });
    expect(stepHost(newDraft())).toEqual({
      satellite: null,
      satellite_folder: null,
    });
  });

  it("never sends one for an approval, which runs nothing", () => {
    const step = {
      ...newDraft(),
      kind: "approval" as const,
      runOn: { satellite: "mac", folder: "/w" },
    };
    expect(stepHost(step)).toEqual({ satellite: null, satellite_folder: null });
  });
});

it("holds a step on a satellite without a folder as incomplete", () => {
  expect(stepHostError({ ...newDraft(), runOn: { satellite: "mac", folder: null } })).toMatch(/folder/);
  expect(stepHostError(newDraft())).toBeNull();
});
