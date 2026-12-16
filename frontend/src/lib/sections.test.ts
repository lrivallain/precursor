import { describe, expect, it } from "vitest";
import { registerSection, updateSection, type SectionPlugin } from "./plugins";
import { browseOpensDrawer, sectionLabel } from "./sections";

describe("browseOpensDrawer", () => {
  it("opens the drawer for sections listed in the sidebar tree", () => {
    for (const mode of ["topics", "chats", "live", "workspaces"]) {
      expect(browseOpensDrawer(mode)).toBe(true);
    }
  });

  it("keeps it closed for sections with their own overview", () => {
    for (const mode of ["agents", "workflows", "steps", "iq"]) {
      expect(browseOpensDrawer(mode)).toBe(false);
    }
  });
});

describe("sectionLabel", () => {
  it("follows a plugin section renamed at runtime (the tab and window titles)", () => {
    const view = () => null;
    registerSection({
      id: "label-test",
      label: "Jarvis",
      icon: view,
      description: "",
      openLabel: "Open",
      colors: {} as SectionPlugin["colors"],
      accent: { light: "#000", dark: "#fff" },
      Sidebar: view,
      Main: view,
    });
    expect(sectionLabel("label-test")).toBe("Jarvis");
    updateSection("label-test", { label: "Friday" });
    expect(sectionLabel("label-test")).toBe("Friday");
  });
});
