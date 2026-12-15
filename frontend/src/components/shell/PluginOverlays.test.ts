import { describe, expect, it } from "vitest";
import { registerOverlay, resolveOverlays } from "../../lib/plugins";

describe("plugin overlays", () => {
  it("shows only the overlays of enabled sections, in their order", () => {
    const A = () => null;
    registerOverlay({ id: "overlay-test-a", Component: A });
    registerOverlay({ id: "overlay-test-b", Component: A });
    expect(
      resolveOverlays(["overlay-test-b", "x", "overlay-test-a"]).map((o) => o.id),
    ).toEqual(["overlay-test-b", "overlay-test-a"]);
    expect(resolveOverlays([])).toEqual([]);
  });
});
