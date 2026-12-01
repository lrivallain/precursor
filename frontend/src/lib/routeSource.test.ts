import { afterEach, describe, expect, it, vi } from "vitest";
import { browserRouteSource, createMemoryRouteSource, locHref, resolveLoc } from "./routeSource";

describe("resolveLoc", () => {
  it("resolves a path, a query or a hash against the current location", () => {
    const base = resolveLoc("/chats/a?q=x#message=1");
    expect(base).toEqual({ pathname: "/chats/a", search: "?q=x", hash: "#message=1" });
    expect(locHref(resolveLoc("?q=y", base))).toBe("/chats/a?q=y");
    expect(locHref(resolveLoc("#event=2", base))).toBe("/chats/a?q=x#event=2");
    expect(locHref(resolveLoc("/topics", base))).toBe("/topics");
  });
});

describe("createMemoryRouteSource", () => {
  it("pushes, replaces and walks its own history", () => {
    const source = createMemoryRouteSource("/topics");
    source.navigate("/chats/a");
    source.navigate("/chats/b", { replace: true });
    source.navigate("/agents");
    expect(source.entries()).toEqual({ urls: ["/topics", "/chats/b", "/agents"], index: 2 });
    source.back();
    expect(locHref(source.location())).toBe("/chats/b");
    // A push from the middle drops the forward entries, like the browser.
    source.navigate("/live");
    expect(source.entries()).toEqual({ urls: ["/topics", "/chats/b", "/live"], index: 2 });
    source.forward();
    expect(source.entries().index).toBe(2);
  });

  it("notifies subscribers on every change, pop listeners on back/forward and resync only", () => {
    const source = createMemoryRouteSource("/");
    const changed = vi.fn();
    const popped = vi.fn();
    const off = source.subscribe(changed);
    source.onPop(popped);
    source.navigate("/chats");
    expect(changed).toHaveBeenCalledTimes(1);
    expect(popped).not.toHaveBeenCalled();
    source.back();
    expect(changed).toHaveBeenCalledTimes(2);
    expect(popped).toHaveBeenCalledTimes(1);
    source.navigate("/topics/id/x#message=1", { resync: true });
    expect(popped).toHaveBeenCalledTimes(2);
    off();
    source.navigate("/iq");
    expect(changed).toHaveBeenCalledTimes(3);
  });

  it("returns a copy of its location", () => {
    const source = createMemoryRouteSource("/a");
    source.location().pathname = "/b";
    expect(source.location().pathname).toBe("/a");
  });
});

describe("browserRouteSource", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubWindow() {
    const target = new EventTarget();
    const location = { pathname: "/", search: "", hash: "" };
    const write = (_state: unknown, _title: string, url: string) => {
      Object.assign(location, resolveLoc(url, location));
    };
    const history = { pushState: vi.fn(write), replaceState: vi.fn(write) };
    vi.stubGlobal("window", Object.assign(target, { location }));
    vi.stubGlobal("history", history);
    vi.stubGlobal("PopStateEvent", class extends Event {});
    return history;
  }

  it("writes the history and fires precursor:navigate, and popstate only on resync", () => {
    const history = stubWindow();
    const changed = vi.fn();
    const popped = vi.fn();
    browserRouteSource.subscribe(changed);
    browserRouteSource.onPop(popped);
    browserRouteSource.navigate("/chats/a?q=x");
    expect(history.pushState).toHaveBeenCalledWith(null, "", "/chats/a?q=x");
    expect(browserRouteSource.location()).toEqual({ pathname: "/chats/a", search: "?q=x", hash: "" });
    expect(changed).toHaveBeenCalledTimes(1);
    expect(popped).not.toHaveBeenCalled();
    browserRouteSource.navigate("/topics/id/t#message=1", { replace: true, resync: true });
    expect(history.replaceState).toHaveBeenCalledTimes(1);
    expect(popped).toHaveBeenCalledTimes(1);
    expect(changed).toHaveBeenCalledTimes(3);
  });
});
