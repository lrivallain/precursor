import { describe, expect, it } from "vitest";
import { identityKey } from "./identityKey";

describe("identityKey", () => {
  it("is stable for an object and differs between objects", () => {
    const a = {};
    const b = () => null;
    expect(identityKey(a)).toBe(identityKey(a));
    expect(identityKey(b)).toBe(identityKey(b));
    expect(identityKey(a)).not.toBe(identityKey(b));
    expect(identityKey({})).not.toBe(identityKey(a));
  });
});
