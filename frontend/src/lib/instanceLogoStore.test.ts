import { afterEach, describe, expect, it, vi } from "vitest";
import { InstanceLogoStore } from "./instanceLogoStore";

const SVG = '<stop stop-color="#38bdf8"/><stop stop-color="#0284c7"/>';

describe("InstanceLogoStore", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("fetches the logo once and serves it marked in each colour", async () => {
    const fetchLogo = vi.fn(async () => new Response(SVG));
    vi.stubGlobal("fetch", fetchLogo);
    const store = new InstanceLogoStore();
    const seen = vi.fn();
    const off = store.subscribe(seen);
    store.ensure("#8b5cf6");
    store.ensure("#8b5cf6");
    store.ensure("#22c55e");
    expect(store.get("#8b5cf6")).toBeNull();
    await vi.waitFor(() => expect(seen).toHaveBeenCalledTimes(2));
    expect(fetchLogo).toHaveBeenCalledTimes(1);
    const violet = store.get("#8b5cf6");
    const green = store.get("#22c55e");
    expect(violet).toMatch(/^data:image\/svg\+xml,/);
    expect(decodeURIComponent(violet ?? "")).not.toContain("#38bdf8");
    expect(green).not.toBe(violet);
    store.ensure("#8b5cf6");
    expect(fetchLogo).toHaveBeenCalledTimes(1);
    off();
  });

  it("tries again after a failed fetch", async () => {
    const fetchLogo = vi.fn(async () => new Response("", { status: 503 }));
    vi.stubGlobal("fetch", fetchLogo);
    const store = new InstanceLogoStore();
    store.ensure("#22c55e");
    await vi.waitFor(() => expect(fetchLogo).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(store.get("#22c55e")).toBeNull();
    fetchLogo.mockImplementation(async () => new Response(SVG));
    store.ensure("#22c55e");
    expect(fetchLogo).toHaveBeenCalledTimes(2);
    await vi.waitFor(() => expect(store.get("#22c55e")).not.toBeNull());
  });
});
