import { describe, expect, it } from "vitest";
import { shortcutsWith } from "../../lib/shortcuts";
import { APP_TAB_ACTIONS } from "./useTabShortcuts";

describe("the installed app's tab keys", () => {
  it("handles exactly the chords the registry lists", () => {
    expect(Object.keys(APP_TAB_ACTIONS).sort()).toEqual(shortcutsWith("chord").map(([id]) => id).sort());
  });
});
