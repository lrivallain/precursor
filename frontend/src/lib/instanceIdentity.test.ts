import { describe, expect, it } from "vitest";
import logo from "../../public/logo.svg?raw";
import { instanceIdentity, markedLogo, withInstance } from "./instanceIdentity";

describe("instanceIdentity", () => {
  it("stays hidden with a single instance", () => {
    expect(instanceIdentity(null)).toBeNull();
    expect(
      instanceIdentity({ instance_name: "default", instance_color: "", instance_count: 1 }),
    ).toBeNull();
  });

  it("names the instance and keeps a valid colour", () => {
    expect(
      instanceIdentity({ instance_name: "work", instance_color: "#2f81f7", instance_count: 2 }),
    ).toEqual({ name: "work", color: "#2f81f7" });
  });

  it("gives an uncoloured or badly coloured instance a stable colour", () => {
    const a = instanceIdentity({ instance_name: "work", instance_color: "", instance_count: 2 });
    const b = instanceIdentity({ instance_name: "work", instance_color: "red;}", instance_count: 3 });
    expect(a?.color).toMatch(/^#[0-9a-f]{6}$/);
    expect(b?.color).toBe(a?.color);
  });
});

describe("withInstance", () => {
  it("appends the name only when shown", () => {
    expect(withInstance("Chats · Precursor", null)).toBe("Chats · Precursor");
    expect(withInstance("Chats · Precursor", { name: "work", color: "#fff" })).toBe(
      "Chats · Precursor · work",
    );
  });
});

describe("markedLogo", () => {
  it("recolours the real logo's dot", () => {
    const out = markedLogo(logo, "#2f81f7");
    expect(out).toContain('fill="#2f81f7"');
    expect(out).not.toContain("#fbbf24");
  });

  it("adds a dot to a logo without one, and ignores an unsafe colour", () => {
    expect(markedLogo("<svg></svg>", "#123")).toContain('<circle cx="50" cy="50" r="12" fill="#123"/>');
    expect(markedLogo(logo, 'x"/><script>')).toBe(logo);
  });
});
