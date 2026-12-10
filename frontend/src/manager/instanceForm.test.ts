import { describe, expect, it } from "vitest";
import { freshColor, nameProblem, parseHex, portProblem } from "./instanceForm";

describe("nameProblem", () => {
  const taken = ["default", "work", "lab"];

  it("accepts a valid, free name", () => {
    expect(nameProblem("personal", taken)).toBe("");
    expect(nameProblem("a", taken)).toBe("");
    expect(nameProblem("x".repeat(32), taken)).toBe("");
    expect(nameProblem("my-lab-2", taken)).toBe("");
  });

  it("refuses what instances.validate_name refuses", () => {
    expect(nameProblem("", taken)).not.toBe("");
    expect(nameProblem("default", taken)).toMatch(/built-in/);
    expect(nameProblem("tray", taken)).toMatch(/reserved/);
    expect(nameProblem("Work", taken)).toMatch(/lowercase/);
    expect(nameProblem("-lab", taken)).toMatch(/lowercase/);
    expect(nameProblem("x".repeat(33), taken)).toMatch(/lowercase/);
    expect(nameProblem("a b", taken)).toMatch(/lowercase/);
  });

  it("refuses a taken name, except the one being renamed", () => {
    expect(nameProblem("work", taken)).toMatch(/already exists/);
    expect(nameProblem("work", taken, "work")).toBe("");
    expect(nameProblem("lab", taken, "work")).toMatch(/already exists/);
  });
});

describe("parseHex", () => {
  it("normalises a hex colour and rejects anything else", () => {
    expect(parseHex(" #AbCdEf ")).toBe("#abcdef");
    expect(parseHex("#abc")).toBe("#abc");
    expect(parseHex("violet")).toBeNull();
    expect(parseHex("#12345")).toBeNull();
  });
});

describe("portProblem", () => {
  it("accepts an empty field or a port in range (1-65535, as the backend)", () => {
    expect(portProblem("")).toBe("");
    expect(portProblem("9100")).toBe("");
    expect(portProblem("1")).toBe("");
    expect(portProblem("80")).toBe("");
    expect(portProblem("65535")).toBe("");
    expect(portProblem("0")).not.toBe("");
    expect(portProblem("65536")).not.toBe("");
    expect(portProblem("70000")).not.toBe("");
    expect(portProblem("91.5")).not.toBe("");
  });
});

describe("freshColor", () => {
  const named = { sky: "#0ea5e9", cyan: "#06b6d4", teal: "#14b8a6" };

  it("picks the first unused named colour", () => {
    expect(freshColor(named, ["#0EA5E9", ""])).toBe("#06b6d4");
    expect(freshColor(named, Object.values(named))).toBe("#0ea5e9");
    expect(freshColor({}, [])).toBe("");
  });
});
