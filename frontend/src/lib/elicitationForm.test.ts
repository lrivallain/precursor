import { describe, expect, it } from "vitest";
import { formErrors, initialValues, localInput, toContent } from "./elicitationForm";
import { elicitationsOf, linkHost, type Elicitation, type ElicitationField } from "./elicitationStore";

function field(over: Partial<ElicitationField> & Pick<ElicitationField, "name" | "type">): ElicitationField {
  return {
    title: over.name,
    description: null,
    required: false,
    default: null,
    format: null,
    min_length: null,
    max_length: null,
    minimum: null,
    maximum: null,
    options: [],
    min_items: null,
    max_items: null,
    ...over,
  };
}

const FIELDS: ElicitationField[] = [
  field({ name: "email", type: "string", format: "email", required: true }),
  field({ name: "count", type: "integer", minimum: 1, maximum: 3, default: 2 }),
  field({ name: "ok", type: "boolean", default: true }),
  field({ name: "tags", type: "multi_enum", max_items: 1, options: [{ value: "a", title: "A" }] }),
  field({ name: "note", type: "string" }),
];

describe("elicitation form", () => {
  it("starts from the server's defaults", () => {
    expect(initialValues(FIELDS)).toEqual({ email: "", count: "2", ok: true, tags: [], note: "" });
  });

  it("names what isn't right yet", () => {
    const values = { ...initialValues(FIELDS), count: "1.5", tags: ["a", "a"] };
    expect(formErrors(FIELDS, values)).toEqual({
      email: "Required.",
      count: "Enter a whole number.",
      tags: "Pick at most 1.",
    });
    expect(formErrors(FIELDS, { ...values, email: "x@y.z", count: "9", tags: [] })).toEqual({
      count: "At most 3.",
    });
  });

  it("shows a timestamp default as the local time it sends", () => {
    const when = [field({ name: "at", type: "string", format: "date-time", default: "2026-12-30T14:05:00Z" })];
    const values = initialValues(when);
    expect(values.at).toBe(localInput("2026-12-30T14:05:00Z"));
    expect(toContent(when, values)).toEqual({ at: "2026-12-30T14:05:00.000Z" });
    expect(localInput("not a date")).toBe("");
  });

  it("counts characters as the server does", () => {
    const short = [field({ name: "t", type: "string", max_length: 1, min_length: 1 })];
    expect(formErrors(short, { t: "😀" })).toEqual({});
    expect(formErrors(short, { t: "😀😀" })).toEqual({ t: "At most 1 characters." });
  });

  it("sends a required field's empty answer where the schema allows it", () => {
    const fields = [
      field({ name: "text", type: "string", required: true }),
      field({ name: "tags", type: "multi_enum", required: true, options: [{ value: "a", title: "A" }] }),
      field({ name: "pick", type: "enum", required: true, options: [{ value: "a", title: "A" }] }),
      field({ name: "mail", type: "string", format: "email", required: true }),
      field({ name: "opt", type: "string" }),
    ];
    const values = initialValues(fields);
    expect(formErrors(fields, values)).toEqual({ pick: "Required.", mail: "Required." });
    const answered = { ...values, pick: "a", mail: "x@y.z" };
    expect(toContent(fields, answered)).toEqual({ text: "", tags: [], pick: "a", mail: "x@y.z" });
  });

  it("sends a local date and time with its offset", () => {
    const when = [field({ name: "at", type: "string", format: "date-time" })];
    expect(toContent(when, { at: "2026-12-30T14:05" })).toEqual({
      at: new Date(2026, 11, 30, 14, 5).toISOString(),
    });
  });

  it("sends typed values and leaves empty optional fields out", () => {
    const values = { ...initialValues(FIELDS), email: "x@y.z", ok: false };
    expect(formErrors(FIELDS, values)).toEqual({});
    expect(toContent(FIELDS, values)).toEqual({ email: "x@y.z", count: 2, ok: false });
  });
});

describe("linkHost", () => {
  it("names the host the browser opens", () => {
    // IDNA 2003 would read "fass.de"; the browser goes to xn--fa-hia.de.
    expect(linkHost({ url: "https://fa\u00df.de/x", url_host: "fass.de" })).toBe("xn--fa-hia.de");
    expect(linkHost({ url: "https://\u0435xample.com/", url_host: null })).toBe("xn--xample-2of.com");
    expect(linkHost({ url: "not a url", url_host: "a.example" })).toBe("a.example");
  });
});

describe("elicitationsOf", () => {
  const base = { expires_at: "2026-12-30T12:05:00Z" } as Elicitation;
  const list = [
    { ...base, id: "a", topic_id: 1, chat_id: null },
    { ...base, id: "b", topic_id: null, chat_id: 1 },
    { ...base, id: "c", topic_id: 1, chat_id: null, expires_at: "2026-12-30T11:00:00Z" },
  ];
  const now = Date.parse("2026-12-30T12:00:00Z");

  it("keeps the open questions of one conversation", () => {
    expect(elicitationsOf(list, "topic", 1, now).map((e) => e.id)).toEqual(["a"]);
    expect(elicitationsOf(list, "chat", 1, now).map((e) => e.id)).toEqual(["b"]);
    expect(elicitationsOf(null, "chat", 1, now)).toEqual([]);
  });
});
