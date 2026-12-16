import { describe, expect, it } from "vitest";
import {
  quickActionChanges,
  registerOverlay,
  registerQuickAction,
  resolveOverlays,
  resolveQuickActions,
} from "./plugins";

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

describe("plugin quick actions", () => {
  const run = () => {};
  const icon = () => null;

  it("resolves the actions of enabled sections, in their order", () => {
    const offA = registerQuickAction({ id: "qa-test-a", label: "A", icon, run });
    const offB = registerQuickAction({ id: "qa-test-b", label: "B", icon, run });
    expect(resolveQuickActions(["qa-test-b", "x", "qa-test-a"]).map((a) => a.id)).toEqual([
      "qa-test-b",
      "qa-test-a",
    ]);
    offA();
    offB();
    expect(resolveQuickActions(["qa-test-a", "qa-test-b"])).toEqual([]);
  });

  it("tells the dock about each change, and an old unregister leaves a newer registration", () => {
    let changes = 0;
    const stop = quickActionChanges.subscribe(() => changes++);
    const off = registerQuickAction({ id: "qa-test-c", label: "Old", icon, run });
    const offNewer = registerQuickAction({ id: "qa-test-c", label: "New", icon, run });
    off();
    expect(resolveQuickActions(["qa-test-c"]).map((a) => a.label)).toEqual(["New"]);
    offNewer();
    expect(resolveQuickActions(["qa-test-c"])).toEqual([]);
    expect(changes).toBe(3);
    stop();
  });

  it("keeps a re-registration of the same action object when the first unregister runs", () => {
    const action = { id: "qa-test-d", label: "Same", icon, run };
    const first = registerQuickAction(action);
    const second = registerQuickAction(action);
    first();
    expect(resolveQuickActions(["qa-test-d"])).toEqual([action]);
    second();
    expect(resolveQuickActions(["qa-test-d"])).toEqual([]);
  });
});
