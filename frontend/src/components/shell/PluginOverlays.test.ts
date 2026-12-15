import { describe, expect, it } from "vitest";
import { registerOverlay, resolveOverlays } from "../../lib/plugins";
import { sectionOf } from "./PluginOverlays";

describe("plugin overlays", () => {
  it("knows the section from the path", () => {
    expect(sectionOf("/jarvis/sessions/abc")).toBe("jarvis");
    expect(sectionOf("/")).toBe("");
  });

  it("shows only the overlays of enabled sections, in their order", () => {
    const A = () => null;
    registerOverlay({ id: "a", Component: A });
    registerOverlay({ id: "b", Component: A });
    expect(resolveOverlays(["b", "x", "a"]).map((o) => o.id)).toEqual(["b", "a"]);
    expect(resolveOverlays([])).toEqual([]);
  });
});
