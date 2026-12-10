import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getVersion = vi.fn();
vi.mock("./api", () => ({ api: { system: { getVersion: () => getVersion() } } }));

const { InstanceIdentityStore } = await import("./useInstanceIdentity");

const TWO = { instance_name: "work", instance_color: "#2f81f7", instance_count: 2 };

describe("InstanceIdentityStore", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    getVersion.mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it("asks once, whatever the number of readers", async () => {
    getVersion.mockResolvedValue(TWO);
    const store = new InstanceIdentityStore();
    const seen = vi.fn();
    store.subscribe(seen);
    store.subscribe(() => {});
    await vi.runAllTimersAsync();
    expect(getVersion).toHaveBeenCalledTimes(1);
    expect(store.get()).toEqual({ name: "work", color: "#2f81f7" });
    expect(seen).toHaveBeenCalledTimes(1);
  });

  it("retries a failed read, backing off up to a minute", async () => {
    getVersion.mockRejectedValue(new Error("offline"));
    const store = new InstanceIdentityStore();
    store.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(getVersion).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(getVersion).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(9_999);
    expect(getVersion).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(getVersion).toHaveBeenCalledTimes(3);
    // 20s, 40s, then capped at 60s.
    await vi.advanceTimersByTimeAsync(20_000 + 40_000 + 60_000);
    expect(getVersion).toHaveBeenCalledTimes(6);
    getVersion.mockResolvedValue(TWO);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(store.get()?.name).toBe("work");
  });

  it("stops retrying when the last reader leaves, and asks again for the next", async () => {
    getVersion.mockRejectedValue(new Error("offline"));
    const store = new InstanceIdentityStore();
    const off = store.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);
    off();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(getVersion).toHaveBeenCalledTimes(1);

    getVersion.mockResolvedValue(TWO);
    store.subscribe(() => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(getVersion).toHaveBeenCalledTimes(2);
    expect(store.get()?.name).toBe("work");
  });

  it("stays empty with a single instance", async () => {
    getVersion.mockResolvedValue({ ...TWO, instance_count: 1 });
    const store = new InstanceIdentityStore();
    const seen = vi.fn();
    store.subscribe(seen);
    await vi.runAllTimersAsync();
    expect(store.get()).toBeNull();
    expect(seen).not.toHaveBeenCalled();
  });
});

describe("instanceLogoStore", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("fetches the logo once per colour and serves it marked", async () => {
    const { instanceLogoStore } = await import("./useInstanceIdentity");
    const fetchLogo = vi.fn(async () => new Response('<stop stop-color="#38bdf8"/><stop stop-color="#0284c7"/>'));
    vi.stubGlobal("fetch", fetchLogo);
    const seen = vi.fn();
    const off = instanceLogoStore.subscribe(seen);
    instanceLogoStore.ensure("#8b5cf6");
    instanceLogoStore.ensure("#8b5cf6");
    expect(instanceLogoStore.get("#8b5cf6")).toBeNull();
    await vi.waitFor(() => expect(seen).toHaveBeenCalled());
    expect(fetchLogo).toHaveBeenCalledTimes(1);
    const href = instanceLogoStore.get("#8b5cf6");
    expect(href).toMatch(/^data:image\/svg\+xml,/);
    expect(decodeURIComponent(href ?? "")).not.toContain("#38bdf8");
    off();
  });

  it("tries again after a failed fetch", async () => {
    const { instanceLogoStore } = await import("./useInstanceIdentity");
    const fetchLogo = vi.fn(async () => new Response("", { status: 503 }));
    vi.stubGlobal("fetch", fetchLogo);
    instanceLogoStore.ensure("#22c55e");
    await vi.waitFor(() => expect(fetchLogo).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    instanceLogoStore.ensure("#22c55e");
    expect(fetchLogo).toHaveBeenCalledTimes(2);
  });
});
