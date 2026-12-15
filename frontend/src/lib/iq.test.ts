import { describe, expect, it } from "vitest";
import { canvasHitTarget, canvasHitUrl, toSearchResult, type IQNavHit } from "./iq";

const hit = (field: IQNavHit["field"]): IQNavHit => ({
  section: "chats",
  field,
  is_title: false,
  entity_id: 7,
  ref: "voice",
  title: "TCP lifecycle",
  snippet: "SYN, SYN-ACK, ACK",
  role: null,
  updated_at: null,
});

describe("toSearchResult", () => {
  it("opens a canvas hit as its conversation", () => {
    expect(toSearchResult(hit("canvas"))).toMatchObject({ section: "chats", field: "message", entity_id: 7 });
  });

  it("keeps the fields search already knows", () => {
    expect(toSearchResult(hit("transcript")).field).toBe("transcript");
    expect(toSearchResult(hit("brief")).field).toBe("summary");
  });
});

describe("canvasHitTarget", () => {
  const url = "http://localhost:8000/ws/canvas/0f8fad5b-d9cb-469f-a165-70867728950e/tcp.canvas.html?chat=voice";

  it("reads where a canvas hit's file is and the conversation beside it", () => {
    expect(canvasHitTarget({ ...hit("canvas"), url })).toEqual({
      slug: "canvas",
      path: "0f8fad5b-d9cb-469f-a165-70867728950e/tcp.canvas.html",
      discussion: { kind: "chat", ref: "voice" },
    });
    expect(canvasHitTarget({ ...hit("canvas"), url: "/ws/notes/kept/a%20b.svg?topic=t1" })).toEqual({
      slug: "notes",
      path: "kept/a b.svg",
      discussion: { kind: "topic", ref: "t1" },
    });
  });

  it("gives the in-app address of the canvas, for a new tab", () => {
    expect(canvasHitUrl({ ...hit("canvas"), url: "/ws/notes/kept/a%20b.svg?topic=t1" })).toBe(
      "/ws/notes/kept/a%20b.svg?topic=t1",
    );
    expect(canvasHitUrl({ ...hit("message"), url: "http://localhost:8000/live/weekly" })).toBeNull();
  });

  it("reads a canvas matched by its title (a title hit)", () => {
    expect(canvasHitTarget({ ...hit("title"), url })?.slug).toBe("canvas");
  });

  it("leaves other hits to their conversation", () => {
    expect(canvasHitTarget({ ...hit("message"), url: "http://localhost:8000/chats/voice" })).toBeNull();
    expect(canvasHitTarget({ ...hit("canvas"), url: null })).toBeNull();
    expect(canvasHitTarget({ ...hit("title"), url: "http://localhost:8000/topics/a/b" })).toBeNull();
  });
});
