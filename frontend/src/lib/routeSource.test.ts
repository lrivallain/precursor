import { afterEach, describe, expect, it, vi } from "vitest";
import {
  browserRouteSource,
  createMemoryRouteSource,
  locHref,
  resolveLoc,
  type RouteSource,
} from "./routeSource";

describe("resolveLoc", () => {
  it("resolves a path, a query or a hash against the current location", () => {
    const base = resolveLoc("/chats/a?q=x#message=1");
    expect(base).toEqual({ pathname: "/chats/a", search: "?q=x", hash: "#message=1" });
    expect(locHref(resolveLoc("?q=y", base))).toBe("/chats/a?q=y");
    expect(locHref(resolveLoc("#event=2", base))).toBe("/chats/a?q=x#event=2");
    expect(locHref(resolveLoc("/topics", base))).toBe("/topics");
  });

  it("keeps a path starting with // as a path, not a host", () => {
    expect(resolveLoc("//evil/x?q=1")).toEqual({ pathname: "//evil/x", search: "?q=1", hash: "" });
    expect(locHref(resolveLoc("?q=2", resolveLoc("//a/b")))).toBe("//a/b?q=2");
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
    source.forward();
    expect(locHref(source.location())).toBe("/agents");
    // A push from the middle drops the forward entries, like the browser.
    source.back();
    source.navigate("/live");
    expect(source.entries()).toEqual({ urls: ["/topics", "/chats/b", "/live"], index: 2 });
    source.forward();
    expect(locHref(source.location())).toBe("/live");
  });

  it("returns a copy of its location", () => {
    const source = createMemoryRouteSource("/a");
    source.location().pathname = "/b";
    expect(source.location().pathname).toBe("/a");
  });
});

// A fake window: an EventTarget with a location the history stub writes, and a
// back() that moves through the stubbed entries and fires popstate.
function stubWindow() {
  const target = new EventTarget();
  const location = { pathname: "/", search: "", hash: "" };
  const entries = [locHref(location)];
  let index = 0;
  const show = () => Object.assign(location, resolveLoc(entries[index]));
  const history = {
    pushState: vi.fn((_state: unknown, _title: string, url: string) => {
      entries.splice(index + 1, entries.length, locHref(resolveLoc(url, location)));
      index = entries.length - 1;
      show();
    }),
    replaceState: vi.fn((_state: unknown, _title: string, url: string) => {
      entries[index] = locHref(resolveLoc(url, location));
      show();
    }),
  };
  vi.stubGlobal("window", Object.assign(target, { location }));
  vi.stubGlobal("history", history);
  vi.stubGlobal("PopStateEvent", class extends Event {});
  const back = () => {
    index -= 1;
    show();
    target.dispatchEvent(new Event("popstate"));
  };
  return { history, back };
}

// The same scenario on any source: which listener ran, in order, with the
// location it saw.
function record(source: RouteSource, back: () => void): string[] {
  const calls: string[] = [];
  const offChange = source.subscribe(() => calls.push(`change ${locHref(source.location())}`));
  const offPop = source.onPop(() => calls.push(`pop ${locHref(source.location())}`));
  source.navigate("/chats/a");
  source.navigate("/chats/a?q=x", { replace: true });
  source.navigate("/topics/id/t#message=1", { resync: true });
  back();
  offChange();
  offPop();
  source.navigate("/iq");
  return calls;
}

const EXPECTED = [
  "change /chats/a",
  "change /chats/a?q=x",
  "pop /topics/id/t#message=1",
  "change /topics/id/t#message=1",
  "pop /chats/a?q=x",
  "change /chats/a?q=x",
];

describe("notifications", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("memory source: pop listeners first, then each subscriber once", () => {
    const source = createMemoryRouteSource("/");
    expect(record(source, () => source.back())).toEqual(EXPECTED);
  });

  it("browser source notifies exactly like the memory source", () => {
    const { history, back } = stubWindow();
    expect(record(browserRouteSource, back)).toEqual(EXPECTED);
    expect(history.pushState).toHaveBeenCalledTimes(3);
    expect(history.replaceState).toHaveBeenCalledWith(null, "", "/chats/a?q=x");
  });

  it("browser source stops listening to the window once unsubscribed", () => {
    stubWindow();
    const changed = vi.fn();
    const off = browserRouteSource.subscribe(changed);
    window.dispatchEvent(new Event("hashchange"));
    expect(changed).toHaveBeenCalledTimes(1);
    off();
    window.dispatchEvent(new Event("hashchange"));
    expect(changed).toHaveBeenCalledTimes(1);
  });
});
