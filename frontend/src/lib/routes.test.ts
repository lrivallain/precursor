import { describe, expect, it } from "vitest";
import { isHomePath, parseAppRoute, parseWsRoute, searchResultUrl, searchTermFromUrl } from "./routes";
import { resolveLoc } from "./routeSource";

const at = (url: string) => resolveLoc(url);

describe("parseAppRoute", () => {
  it("reads each core section from the path", () => {
    expect(parseAppRoute(at("/")).mode).toBe("topics");
    expect(parseAppRoute(at("/chats/my-chat")).chatSlug).toBe("my-chat");
    expect(parseAppRoute(at("/chats/id/abc")).chatPublicId).toBe("abc");
    expect(parseAppRoute(at("/live/standup")).liveSlug).toBe("standup");
    expect(parseAppRoute(at("/agents/uuid-1")).agentRef).toBe("uuid-1");
    expect(parseAppRoute(at("/steps/7")).stepPlanRef).toBe(7);
    expect(parseAppRoute(at("/iq")).mode).toBe("iq");
    expect(parseAppRoute(at("/ws/notes/a.md")).mode).toBe("workspaces");
  });

  it("parses topic paths and permalinks", () => {
    expect(parseAppRoute(at("/topics/work/parent/child%20x")).topicPath).toEqual(["work", "parent", "child x"]);
    expect(parseAppRoute(at("/topics/id/u-1")).topicPublicId).toBe("u-1");
    expect(parseAppRoute(at("/t/u-2")).topicPublicId).toBe("u-2");
  });

  it("parses a workflow run deep link", () => {
    const r = parseAppRoute(at("/workflows/3/run/LATEST"));
    expect(r).toMatchObject({ mode: "workflows", workflowRef: 3, workflowRunRef: "latest" });
    expect(parseAppRoute(at("/workflows/x/run/abc"))).toMatchObject({ workflowRef: null, workflowRunRef: null });
  });

  it("hands a plugin section its segments and hash", () => {
    const r = parseAppRoute(at("/kanban/board/1?q=x#card=2"));
    expect(r).toMatchObject({ mode: "kanban", pluginSegments: ["board", "1"], pluginHash: "card=2" });
  });
});

describe("parseWsRoute", () => {
  it("is closed outside /ws", () => {
    expect(parseWsRoute(at("/topics")).open).toBe(false);
  });

  it("reads the workspace, file and discussion", () => {
    expect(parseWsRoute(at("/ws/notes/dir/a%20b.md?chat=c1"))).toEqual({
      open: true,
      slug: "notes",
      path: "dir/a b.md",
      discussion: { kind: "chat", ref: "c1" },
    });
    expect(parseWsRoute(at("/ws?topic=t1")).discussion).toEqual({ kind: "topic", ref: "t1" });
  });
});

describe("searchTermFromUrl and isHomePath", () => {
  it("reads ?q=", () => {
    expect(searchTermFromUrl(at("/chats/a?q=hello%20world"))).toBe("hello world");
    expect(searchTermFromUrl(at("/chats/a"))).toBe("");
  });

  it("is home only at the root", () => {
    expect(isHomePath(at("/"))).toBe(true);
    expect(isHomePath(at("/?q=x#y"))).toBe(true);
    expect(isHomePath(at("/topics"))).toBe(false);
  });
});

describe("searchResultUrl", () => {
  const hit = { section: "topics", field: "message", is_title: false, entity_id: 7, ref: "q3 plan", title: "", snippet: "", role: null, updated_at: null } as const;

  it("opens the hit by its handle, with the highlight in ?q=", () => {
    expect(searchResultUrl(hit, " roadmap ")).toBe("/topics/q3%20plan?q=roadmap");
    expect(searchResultUrl({ ...hit, section: "agents", ref: "abc" }, "")).toBe("/agents/abc");
    expect(parseAppRoute(at(searchResultUrl({ ...hit, section: "chats", ref: "c" }, "x")!)).chatSlug).toBe("c");
  });

  it("is null without a handle", () => {
    expect(searchResultUrl({ ...hit, ref: null }, "x")).toBeNull();
  });
});
