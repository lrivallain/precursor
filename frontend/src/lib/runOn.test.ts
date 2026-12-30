import { describe, expect, it } from "vitest";

import { agentFolders, inFolders, runOnError, runOnLabel, runOnOptions } from "./runOn";

describe("runOnOptions", () => {
  const satellites = [
    { name: "mac", online: true, agents: true },
    { name: "nas", online: true, agents: false },
    { name: "pc", online: false },
  ];

  it("lists the gateway and the satellites that can run agents", () => {
    expect(runOnOptions(satellites, null).map((o) => o.value)).toEqual(["", "mac"]);
  });

  it("keeps the current satellite, saying why it can't run agents now", () => {
    expect(runOnOptions(satellites, "pc").at(-1)).toEqual({
      value: "pc",
      label: "pc (offline)",
    });
    expect(runOnOptions(satellites, "nas").at(-1)?.label).toBe("nas (no Copilot CLI)");
    expect(runOnOptions(satellites, "gone").at(-1)?.label).toBe("gone (not paired)");
  });
});

describe("folders", () => {
  it("keeps the roots that let agents run", () => {
    expect(agentFolders([{ path: "/a", agents: true }, { path: "/b" }])).toEqual(["/a"]);
  });

  it("tells a folder inside one, whatever the separator", () => {
    expect(inFolders("/Users/me/x/y", ["/Users/me/x"])).toBe(true);
    expect(inFolders("/Users/me/xy", ["/Users/me/x"])).toBe(false);
    expect(inFolders("C:\\work\\repo", ["C:\\work\\"])).toBe(true);
    expect(runOnError({ satellite: "nas", folder: "\\\\srv\\share" }, null)).toBeNull();
  });
});

describe("runOnError", () => {
  it("accepts the gateway and an absolute folder in an agents root", () => {
    expect(runOnError({ satellite: null, folder: null }, null)).toBeNull();
    expect(runOnError({ satellite: "mac", folder: "/w/x" }, ["/w"])).toBeNull();
    expect(runOnError({ satellite: "mac", folder: "/w/x" }, null)).toBeNull();
  });

  it("refuses no folder, a relative or ~ path, or one outside the roots", () => {
    expect(runOnError({ satellite: "mac", folder: " " }, null)).toMatch(/Choose/);
    expect(runOnError({ satellite: "mac", folder: "~/x" }, null)).toMatch(/absolute/);
    expect(runOnError({ satellite: "mac", folder: "/elsewhere" }, ["/w"])).toMatch(/isn't in/);
  });
});

it("labels where an agent runs", () => {
  expect(runOnLabel({ satellite: "mac", folder: "/w" })).toBe("on mac · /w");
  expect(runOnLabel({ satellite: null, folder: null })).toBeNull();
});
