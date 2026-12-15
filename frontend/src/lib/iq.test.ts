import { describe, expect, it } from "vitest";
import { toSearchResult, type IQNavHit } from "./iq";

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
