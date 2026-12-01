import { describe, expect, it } from "vitest";
import { tabUrl } from "./tabs";
import { TabsStore, type TabsEnv } from "./tabsStore";

function memoryStorage() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

let windows = 0;

// A fake window: a browser history of entries carrying the app's `pos`.
function fakeWindow(url = "/") {
  const entries = [{ url, pos: null as number | null }];
  let index = 0;
  const win = windows++;
  let ids = 0;
  let clock = 1;
  const env: TabsEnv = {
    url: () => entries[index].url,
    historyPos: () => entries[index].pos,
    writeUrl(next, pos, replace) {
      if (replace) entries[index] = { url: next, pos };
      else {
        entries.splice(index + 1, entries.length, { url: next, pos });
        index = entries.length - 1;
      }
    },
    session: memoryStorage(),
    local: memoryStorage(),
    now: () => clock++,
    newId: () => `w${win}-${ids++}`,
    reloaded: () => false,
  };
  const go = (delta: number) => {
    index += delta;
    return entries[index].pos;
  };
  // What the browser does for a fragment navigation: a new entry, no state.
  const visitHash = (hash: string) => {
    const page = entries[index].url.split("#", 1)[0];
    entries.splice(index + 1, entries.length, { url: page + hash, pos: null });
    index = entries.length - 1;
    return null;
  };
  return { env, go, visitHash, url: () => entries[index].url };
}

describe("TabsStore", () => {
  it("keeps the address bar on the active tab and each tab on its own route", () => {
    const win = fakeWindow("/chats/a");
    const store = new TabsStore(win.env);
    const first = store.active().id;
    const second = store.open("/iq");
    expect(win.url()).toBe("/iq");
    store.source(second).navigate("/iq?x=1");
    store.source(first).navigate("/chats/b");
    expect(win.url()).toBe("/iq?x=1");
    store.activate(first);
    expect(win.url()).toBe("/chats/b");
    expect(store.source(second).location().search).toBe("?x=1");
  });

  it("moves only the active tab's history on Back and Forward", () => {
    const win = fakeWindow("/a");
    const store = new TabsStore(win.env);
    const tab = store.active().id;
    store.source(tab).navigate("/b");
    const pops: string[] = [];
    store.source(tab).onPop(() => pops.push(store.source(tab).location().pathname));
    store.onPopState(win.go(-1));
    expect(win.url()).toBe("/a");
    store.onPopState(win.go(1));
    expect(pops).toEqual(["/a", "/b"]);
  });

  it("takes a fragment navigation as a new entry of the active tab, not as Back", () => {
    const win = fakeWindow("/a");
    const store = new TabsStore(win.env);
    const tab = store.active().id;
    store.source(tab).navigate("/b");
    store.onPopState(win.visitHash("#message=1"));
    expect(win.url()).toBe("/b#message=1");
    expect(store.source(tab).location().hash).toBe("#message=1");
    store.onPopState(win.go(-1));
    expect(win.url()).toBe("/b");
  });

  it("forgets the route sources of the tabs it closes", () => {
    const store = new TabsStore(fakeWindow("/").env);
    const keep = store.active().id;
    const other = store.open("/iq");
    const source = store.source(other);
    store.closeOthers(keep);
    store.reopenClosed();
    expect(store.source(other)).not.toBe(source);
  });

  it("only mounts the active tab, and discards the least recent past the cap", () => {
    const store = new TabsStore(fakeWindow("/").env);
    store.setMaxMounted(2);
    const a = store.active().id;
    const b = store.open("/chats/x");
    const bg = store.open("/iq", { background: true });
    expect(store.isMounted(bg)).toBe(false);
    store.activate(bg);
    expect([a, b, bg].map((id) => store.isMounted(id))).toEqual([false, true, true]);
  });

  it("merges a permalink tab into the tab already showing its target once it resolves", async () => {
    const win = fakeWindow("/topics/work/plan");
    const store = new TabsStore(win.env);
    const first = store.active().id;
    const link = store.open("/t/uuid-1");
    store.source(link).navigate("/topics/work/plan", { replace: true });
    await Promise.resolve();
    expect(store.tabs().map((t) => t.id)).toEqual([first]);
    expect(store.active().id).toBe(first);
    expect(store.state().closed).toHaveLength(0);
  });

  it("hands a merged permalink's message link to the surviving tab, which re-syncs", async () => {
    const win = fakeWindow("/topics/work/plan");
    const store = new TabsStore(win.env);
    const first = store.active().id;
    const pops: string[] = [];
    store.source(first).onPop(() => pops.push(store.source(first).location().hash));
    const link = store.open("/t/uuid-1#message=9");
    store.source(link).navigate("/topics/work/plan#message=9", { replace: true });
    await Promise.resolve();
    expect(win.url()).toBe("/topics/work/plan#message=9");
    expect(pops).toEqual(["#message=9"]);
  });

  it("re-syncs an open tab that a link moves to another URL", () => {
    const store = new TabsStore(fakeWindow("/workflows/4/run/1").env);
    const tab = store.active().id;
    const pops: string[] = [];
    store.source(tab).onPop(() => pops.push(store.source(tab).location().pathname));
    store.open("/iq");
    expect(store.open("/workflows/4/run/2")).toBe(tab);
    expect(pops).toEqual(["/workflows/4/run/2"]);
  });

  it("restores its tabs on reload and leaves a snapshot for the next window", () => {
    const win = fakeWindow("/");
    const store = new TabsStore(win.env);
    store.open("/chats/a");
    const reloaded = new TabsStore(win.env);
    expect(reloaded.tabs()).toHaveLength(2);
    expect(tabUrl(reloaded.active())).toBe("/chats/a");

    store.snapshot();
    const next = fakeWindow("/");
    next.env.local = win.env.local;
    expect(new TabsStore(next.env).tabs()).toHaveLength(2);
  });

  it("keeps the last closed window's snapshot when another window reloads", () => {
    const closed = fakeWindow("/");
    const first = new TabsStore(closed.env);
    first.open("/chats/a");
    first.snapshot();

    const other = fakeWindow("/iq");
    other.env.local = closed.env.local;
    const second = new TabsStore(other.env);
    second.snapshot(); // pagehide of a reload
    other.env.reloaded = () => true;
    new TabsStore(other.env);

    const fresh = fakeWindow("/");
    fresh.env.local = closed.env.local;
    expect(new TabsStore(fresh.env).tabs().map((t) => tabUrl(t))).toEqual(["/", "/chats/a"]);
  });

  it("reports what a tab shows and finds it from another tab", () => {
    const store = new TabsStore(fakeWindow("/").env);
    const first = store.active().id;
    store.report(first, "Plan · Topics · Precursor", { kind: "topic", id: 3 });
    store.open("/iq");
    expect(store.findTarget({ kind: "topic", id: 3 })?.id).toBe(first);
    expect(store.findTarget({ kind: "chat", id: 3 })).toBeUndefined();
  });
});
