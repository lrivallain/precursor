import { describe, expect, it, vi } from "vitest";
import { WorkspaceRegistry } from "./workspaceRegistry";

interface Handle {
  name: string;
  open: (id: number) => number;
}

function handle(name: string): { current: Handle } {
  return { current: { name, open: vi.fn((id: number) => id) } };
}

describe("WorkspaceRegistry", () => {
  it("is a no-op when no workspace is registered", () => {
    const registry = new WorkspaceRegistry<Handle>();
    expect(registry.active()).toBeNull();
    expect(registry.activeId()).toBeNull();
    expect(registry.dispatch((h) => h.open(1))).toBeUndefined();
  });

  it("makes the first registered workspace active", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const a = handle("a");
    registry.register("a", a);
    registry.register("b", handle("b"));
    expect(registry.activeId()).toBe("a");
    expect(registry.dispatch((h) => h.open(7))).toBe(7);
    expect(a.current.open).toHaveBeenCalledWith(7);
  });

  it("dispatches to the active workspace only", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const a = handle("a");
    const b = handle("b");
    registry.register("a", a);
    registry.register("b", b);
    registry.activate("b");
    registry.dispatch((h) => h.open(3));
    expect(b.current.open).toHaveBeenCalledWith(3);
    expect(a.current.open).not.toHaveBeenCalled();
  });

  it("reaches the latest handle behind a registration", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const ref = handle("first");
    registry.register("a", ref);
    ref.current = { ...ref.current, name: "second" };
    expect(registry.dispatch((h) => h.name)).toBe("second");
  });

  it("leaves none active when the active workspace unregisters", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const offA = registry.register("a", handle("a"));
    registry.register("b", handle("b"));
    offA();
    expect(registry.active()).toBeNull();
    expect(registry.dispatch((h) => h.open(1))).toBeUndefined();
  });

  it("ignores an unknown id and a stale unregister", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const offFirst = registry.register("a", handle("first"));
    registry.activate("missing");
    expect(registry.activeId()).toBe("a");
    // StrictMode re-registers the same id; the first cleanup must not drop it.
    registry.register("a", handle("second"));
    offFirst();
    expect(registry.dispatch((h) => h.name)).toBe("second");
  });

  it("notifies on register, activate and unregister", () => {
    const registry = new WorkspaceRegistry<Handle>();
    const listener = vi.fn();
    registry.subscribe(listener);
    const off = registry.register("a", handle("a"));
    registry.register("b", handle("b"));
    registry.activate("b");
    off();
    expect(listener).toHaveBeenCalledTimes(4);
  });

  it("elects one reader on screen per match, the active one first", () => {
    const registry = new WorkspaceRegistry<Handle>();
    registry.register("a", handle("a"));
    registry.register("b", handle("b"));
    registry.register("c", handle("c"));
    registry.setVisible("b", true);
    registry.setVisible("c", true);
    const isBorC = (h: Handle) => h.name !== "a";
    expect(registry.isReader("b", isBorC)).toBe(true);
    expect(registry.isReader("c", isBorC)).toBe(false);
    registry.activate("c");
    expect(registry.isReader("c", isBorC)).toBe(true);
    expect(registry.isReader("b", () => false)).toBe(true);
  });
});

