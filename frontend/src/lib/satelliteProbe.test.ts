import { describe, expect, it } from "vitest";
import { parseProbe } from "./satelliteProbe";

describe("parseProbe", () => {
  it("takes a satellite's answer", () => {
    expect(parseProbe({ satellite: "mac", area: "http://localhost:9002/_satellite/" })).toEqual({
      satellite: "mac",
      area: "http://localhost:9002/_satellite/",
    });
  });

  it("refuses anything else, such as another address", () => {
    expect(parseProbe(null)).toBeNull();
    expect(parseProbe("<html>")).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "https://evil.example/_satellite/" })).toBeNull();
    expect(parseProbe({ satellite: "mac", area: "http://localhost:9002/elsewhere" })).toBeNull();
  });
});
