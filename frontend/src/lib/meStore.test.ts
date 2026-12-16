import { describe, expect, it, vi } from "vitest";
import { githubIdentityChanges } from "./githubAccounts";
import { MeStore, initialsOf, personaOf } from "./meStore";
import type { Me } from "./types";

const OCTO: Me = {
  github: {
    login: "octo",
    name: "Octo Cat",
    avatar_url: "https://example.test/octo.png",
    html_url: "https://example.test/octo",
  },
  github_token_source: "gh-cli",
  proxy_user: null,
};

async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("MeStore", () => {
  it("reads the persona once for every reader", async () => {
    const fetchMe = vi.fn().mockResolvedValue(OCTO);
    const store = new MeStore(fetchMe);
    const off = [store.subscribe(() => {}), store.subscribe(() => {})];
    await settle();
    expect(fetchMe).toHaveBeenCalledTimes(1);
    expect(store.get()).toBe(OCTO);
    off.forEach((o) => o());
    store.subscribe(() => {});
    await settle();
    expect(fetchMe).toHaveBeenCalledTimes(1);
  });

  it("reads again when the GitHub identity changes", async () => {
    const fetchMe = vi.fn().mockResolvedValue(OCTO);
    const store = new MeStore(fetchMe);
    store.subscribe(() => {});
    await settle();
    githubIdentityChanges.emit();
    await settle();
    expect(fetchMe).toHaveBeenCalledTimes(2);
  });

  it("shows a guest after a failed read, and retries it backing off", async () => {
    vi.useFakeTimers();
    try {
      const fetchMe = vi.fn().mockRejectedValueOnce(new Error("starting")).mockRejectedValueOnce(new Error("starting"));
      fetchMe.mockResolvedValue(OCTO);
      const store = new MeStore(fetchMe);
      store.subscribe(() => {});
      await vi.advanceTimersByTimeAsync(0);
      expect(store.get()?.github).toBeNull();
      await vi.advanceTimersByTimeAsync(5_000);
      expect(fetchMe).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(9_999);
      expect(fetchMe).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(store.get()).toBe(OCTO);
    } finally {
      vi.useRealTimers();
    }
  });

  it("drops a read that fails after the last reader left, without retrying it", async () => {
    vi.useFakeTimers();
    try {
      let reject: (error: Error) => void = () => {};
      const fetchMe = vi.fn(() => new Promise<Me>((_, r) => (reject = r)));
      const store = new MeStore(fetchMe);
      const off = store.subscribe(() => {});
      off();
      reject(new Error("offline"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(fetchMe).toHaveBeenCalledTimes(1);
      expect(store.get()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops retrying once nobody reads it", async () => {
    vi.useFakeTimers();
    try {
      const fetchMe = vi.fn().mockRejectedValue(new Error("offline"));
      const store = new MeStore(fetchMe);
      const off = store.subscribe(() => {});
      await vi.advanceTimersByTimeAsync(0);
      off();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(fetchMe).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("personaOf", () => {
  it("names a GitHub persona with its picture", () => {
    expect(personaOf(OCTO)).toEqual({
      label: "Octo Cat",
      avatarUrl: "https://example.test/octo.png",
      initials: null,
      proxyUser: null,
    });
  });

  it("draws a proxy-only sign-in with its initials, and a guest with neither", () => {
    const proxied = { github: null, github_token_source: "none", proxy_user: "jane.doe@corp.com" } as Me;
    expect(personaOf(proxied)).toMatchObject({ label: "jane.doe@corp.com", initials: "JD", avatarUrl: null });
    expect(personaOf(null)).toMatchObject({ label: "Guest", initials: null, avatarUrl: null });
  });

  it("takes two letters for initials", () => {
    expect(initialsOf("jdoe")).toBe("JD");
    expect(initialsOf("")).toBeNull();
  });
});
