import { describe, expect, it } from "vitest";
import { syncThemeColor, THEME_COLORS } from "./theme";

function meta(media: string | null) {
  return {
    content: "#0b0b0b",
    media,
    removeAttribute(name: string) {
      if (name === "media") this.media = null;
    },
  };
}

describe("syncThemeColor", () => {
  it("puts every theme-color meta on the dark colour and drops its media", () => {
    const metas = [meta("(prefers-color-scheme: light)"), meta("(prefers-color-scheme: dark)")];
    syncThemeColor(metas, true);
    expect(metas.map((m) => [m.content, m.media])).toEqual([
      [THEME_COLORS.dark, null],
      [THEME_COLORS.dark, null],
    ]);
  });

  it("uses the light colour for the light theme", () => {
    const metas = [meta(null)];
    syncThemeColor(metas, false);
    expect(metas[0].content).toBe(THEME_COLORS.light);
  });

  it("uses the instance's tint over either theme", () => {
    const metas = [meta(null)];
    syncThemeColor(metas, true, "#8b5cf6");
    expect(metas[0].content).toBe("#8b5cf6");
  });
});
