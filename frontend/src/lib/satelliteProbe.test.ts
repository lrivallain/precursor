import { describe, expect, it } from "vitest";
import { parseProbe } from "./satelliteProbe";

describe("parseProbe", () => {
  it("takes a satellite's answer", () => {
    expect(parseProbe({ satellite: "mac", area: "http://[::1]:9002/_satellite/" })).toEqual({
      satellite: "mac",
      area: "http://[::1]:9002/_satellite/",
    });
    expect(parseProbe({ satellite: "mac", area: "http://127.0.0.1:9002/_satellite/" })).not.toBeNull();
  });

  it("takes a satellite without an area of its own (no IPv6)", () => {
    expect(parseProbe({ satellite: "mac", area: null })).toEqual({ satellite: "mac", area: null });
  });

  it("refuses anything else, such as another address", () => {
    expect(parseProbe(null)).toBeNull();
    expect(parseProbe("<html>")).toBeNull();
    expect(parseProbe({ satellite: "mac" })).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "https://evil.example/_satellite/" })).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "http://[::1]:9002/elsewhere" })).toBeNull();
    // localhost served the gateway's UI before: never the area's origin.
    expect(parseProbe({ satellite: "mac", area: "http://localhost:9002/_satellite/" })).toBeNull();
  });
});
