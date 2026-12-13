import { describe, expect, it } from "vitest";
import { CATEGORIES, initialSettingsCategory, type Category } from "./panelConfig";

describe("initialSettingsCategory", () => {
  it("keeps a known tab and a plugin page", () => {
    expect(initialSettingsCategory("backup")).toBe("backup");
    expect(initialSettingsCategory("plugin:demo")).toBe("plugin:demo");
  });

  it("falls back to the first tab for none or a removed one", () => {
    expect(initialSettingsCategory(undefined)).toBe("appearance");
    expect(initialSettingsCategory("updates" as Category)).toBe("appearance");
  });

  it("has no Updates tab any more", () => {
    expect(CATEGORIES.some((c) => (c.id as string) === "updates")).toBe(false);
  });
});
