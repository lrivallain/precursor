import { describe, expect, it } from "vitest";
import { parseWsRoute } from "./routes";
import { isEditable } from "./workspaceFileTypes";
import {
  FolderRequests,
  baseName,
  childPath,
  foldersTo,
  SATELLITE_SLUG,
  satelliteFilesUrl,
  satelliteRawUrl,
  separatorOf,
} from "./satelliteFiles";

describe("satellite paths", () => {
  it("keep the satellite's own separator", () => {
    expect(separatorOf("/Users/me/projects")).toBe("/");
    expect(separatorOf("C:\\Users\\me")).toBe("\\");
    expect(childPath("/Users/me", "notes.md")).toBe("/Users/me/notes.md");
    expect(childPath("/", "etc")).toBe("/etc");
    expect(childPath("C:\\Users\\me", "notes.md")).toBe("C:\\Users\\me\\notes.md");
    expect(baseName("/Users/me/notes.md")).toBe("notes.md");
    expect(baseName("C:\\Users\\me\\notes.md")).toBe("notes.md");
  });

  it("open the folders down to a file a link names", () => {
    expect(foldersTo("/Users/me", "/Users/me/a/b/c.txt")).toEqual([
      "/Users/me",
      "/Users/me/a",
      "/Users/me/a/b",
    ]);
    expect(foldersTo("C:\\data\\", "C:\\data\\x\\y.txt")).toEqual(["C:\\data\\", "C:\\data\\x"]);
    // A whole drive or "/" shared: the root keeps its own name, the row's key.
    expect(foldersTo("C:\\", "C:\\x\\y.txt")).toEqual(["C:\\", "C:\\x"]);
    expect(foldersTo("/", "/etc/hosts")).toEqual(["/", "/etc"]);
    expect(foldersTo("/Users/me", "/Users/meow/x.txt")).toEqual([]);
  });
});

describe("satellite URLs", () => {
  it("open a satellite under /ws without clashing with a workspace", () => {
    const url = satelliteFilesUrl("mac", "/Users/me/a b.md");
    expect(url).toBe("/ws/~satellite/mac?path=%2FUsers%2Fme%2Fa%20b.md");
    const [pathname, search] = url.split("?");
    expect(parseWsRoute({ pathname, search: `?${search}`, hash: "" })).toMatchObject({
      slug: SATELLITE_SLUG,
      path: "mac",
    });
  });

  it("fetch a file's bytes, inline or to download", () => {
    expect(satelliteRawUrl("mac", "/a/b.png")).toBe("/api/satellite-files/mac/raw?path=%2Fa%2Fb.png");
    expect(satelliteRawUrl("mac", "/a/b.png", true)).toMatch(/&download=true$/);
  });
});

describe("a satellite's dotfiles", () => {
  it("read as text by their own name, whatever the separator", () => {
    expect(isEditable(baseName("/Users/me/project/.gitignore"))).toBe(true);
    expect(isEditable(baseName("C:\\project\\.env"))).toBe(true);
  });
});

describe("FolderRequests", () => {
  it("drops a listing that comes back after a Reload", () => {
    const requests = new FolderRequests();
    const old = requests.begin("/a");
    expect(old).not.toBeNull();
    expect(requests.begin("/a")).toBeNull(); // asked once
    requests.reset(); // Reload
    const fresh = requests.begin("/a");
    expect(fresh).not.toBeNull();
    // The old answer, late: dropped, and its failure can't unmark the new one.
    expect(requests.isCurrent(old!)).toBe(false);
    requests.failed(old!, "/a");
    expect(requests.begin("/a")).toBeNull();
    expect(requests.isCurrent(fresh!)).toBe(true);
    requests.failed(fresh!, "/a");
    expect(requests.begin("/a")).not.toBeNull(); // a failure asks again
  });
});
