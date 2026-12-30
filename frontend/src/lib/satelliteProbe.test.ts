import { describe, expect, it } from "vitest";
import { parseProbe } from "./satelliteProbe";

describe("parseProbe", () => {
  it("takes a satellite's answer", () => {
    expect(parseProbe({ satellite: "mac", area: "http://[::1]:9002/_satellite/", embeddable: true })).toEqual({
      satellite: "mac",
      area: "http://[::1]:9002/_satellite/",
      embeddable: true,
    });
    expect(parseProbe({ satellite: "mac", area: "http://[::1]:9002/_satellite/" })?.embeddable).toBe(false);
    expect(parseProbe({ satellite: "mac", area: "http://127.0.0.1:9002/_satellite/" })).not.toBeNull();
  });

  it("refuses anything else, such as another address", () => {
    expect(parseProbe(null)).toBeNull();
    expect(parseProbe("<html>")).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "https://evil.example/_satellite/" })).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "http://[::1]:9002/elsewhere" })).toBeNull();
    // localhost served the gateway's UI before: never the area's origin.
    expect(parseProbe({ satellite: "mac", area: "http://localhost:9002/_satellite/" })).toBeNull();
  });
});
