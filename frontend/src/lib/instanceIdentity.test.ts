import { describe, expect, it } from "vitest";
import logo from "../../public/logo.svg?raw";
import {
  instanceColor,
  instanceIdentity,
  isHexColor,
  logoTint,
  markedLogo,
  shade,
  withInstance,
} from "./instanceIdentity";

describe("instanceIdentity", () => {
  it("stays hidden with a single instance", () => {
    expect(instanceIdentity(null)).toBeNull();
    expect(
      instanceIdentity({ instance_name: "default", instance_color: "", instance_count: 1 }),
    ).toBeNull();
  });

  it("shows a lone default once it was given a name or a colour", () => {
    const lone = { instance_name: "default", instance_count: 1 };
    expect(instanceIdentity({ ...lone, instance_label: "default", instance_color: "" })).toBeNull();
    expect(instanceIdentity({ ...lone, instance_label: "home", instance_color: "" })).toMatchObject({
      name: "home",
      tinted: false,
    });
    expect(
      logoTint(instanceIdentity({ ...lone, instance_label: "default", instance_color: "#ec4899" })),
    ).toBe("#ec4899");
  });

  it("names the instance and keeps a valid colour", () => {
    expect(
      instanceIdentity({ instance_name: "work", instance_color: "#2f81f7", instance_count: 2 }),
    ).toEqual({ name: "work", color: "#2f81f7", tinted: true });
  });

  it("shows default's label and tints it only once given a colour", () => {
    const plain = instanceIdentity({
      instance_name: "default",
      instance_label: "home",
      instance_color: "",
      instance_count: 2,
    });
    expect(plain).toMatchObject({ name: "home", tinted: false });
    expect(logoTint(plain)).toBeNull();
    const coloured = instanceIdentity({
      instance_name: "default",
      instance_label: "home",
      instance_color: "#ec4899",
      instance_count: 2,
    });
    expect(logoTint(coloured)).toBe("#ec4899");
    expect(withInstance("Chats", coloured)).toBe("Chats · home");
  });

  it("gives an uncoloured or badly coloured instance a stable colour", () => {
    const a = instanceIdentity({ instance_name: "work", instance_color: "", instance_count: 2 });
    const b = instanceIdentity({ instance_name: "work", instance_color: "red;}", instance_count: 3 });
    expect(a?.color).toMatch(/^#[0-9a-f]{6}$/);
    expect(b?.color).toBe(a?.color);
  });
});

describe("instanceColor", () => {
  it("keeps a valid registry colour, else derives a stable one from the name", () => {
    expect(instanceColor("work", "#2f81f7")).toBe("#2f81f7");
    expect(instanceColor("work", "")).toMatch(/^#[0-9a-f]{6}$/);
    expect(instanceColor("work", "red;}")).toBe(instanceColor("work", null));
    expect(instanceIdentity({ instance_name: "work", instance_color: "", instance_count: 2 })?.color).toBe(
      instanceColor("work", ""),
    );
  });

  it("recognises hex colours only", () => {
    expect(isHexColor("#abc")).toBe(true);
    expect(isHexColor("#AABBCC")).toBe(true);
    expect(isHexColor("abc")).toBe(false);
    expect(isHexColor("#abcd")).toBe(false);
  });
});

describe("withInstance", () => {
  it("appends the name only when shown", () => {
    expect(withInstance("Chats · Precursor", null)).toBe("Chats · Precursor");
    expect(withInstance("Chats · Precursor", { name: "work", color: "#fff", tinted: true })).toBe(
      "Chats · Precursor · work",
    );
  });
});

describe("markedLogo", () => {
  it("recolours the real logo's bubble and keeps its amber dot", () => {
    const out = markedLogo(logo, "#8b5cf6");
    expect(out).not.toContain("#38bdf8");
    expect(out).not.toContain("#0284c7");
    expect(out).toContain(`stop-color="${shade("#8b5cf6", 0.25)}"`);
    expect(out).toContain(`stop-color="${shade("#8b5cf6", -0.25)}"`);
    expect(out).toContain("#fbbf24");
  });

  it("adds a dot to a logo without the gradient, and ignores an unsafe colour", () => {
    expect(markedLogo("<svg></svg>", "#123")).toContain('<circle cx="50" cy="50" r="12" fill="#123"/>');
    expect(markedLogo(logo, 'x"/><script>')).toBe(logo);
  });
});

describe("shade", () => {
  it("mixes towards white or black, short hex included", () => {
    expect(shade("#000000", 0.5)).toBe("#808080");
    expect(shade("#ffffff", -0.5)).toBe("#808080");
    expect(shade("#fff", 0)).toBe("#ffffff");
  });
});

describe("logoTint", () => {
  it("tints a named instance and leaves default its logo", () => {
    expect(logoTint({ name: "work", color: "#8b5cf6", tinted: true })).toBe("#8b5cf6");
    expect(logoTint({ name: "default", color: "#ec4899", tinted: false })).toBeNull();
    expect(logoTint(null)).toBeNull();
  });
});
