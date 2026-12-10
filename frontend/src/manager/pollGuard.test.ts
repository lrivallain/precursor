import { describe, expect, it } from "vitest";
import { Generations, PollFailures } from "./pollGuard";

describe("Generations", () => {
  it("keeps a poll that started after the last applied action", () => {
    const g = new Generations();
    expect(g.isStale(g.ticket())).toBe(false);
    g.actionStarted();
    g.actionApplied();
    expect(g.isStale(g.ticket())).toBe(false);
  });

  it("drops a poll that started before an action applied its snapshot", () => {
    const g = new Generations();
    const before = g.ticket();
    g.actionStarted();
    const during = g.ticket();
    g.actionApplied();
    expect(g.isStale(before)).toBe(true);
    expect(g.isStale(during)).toBe(true);
  });

  it("keeps a poll when the action applied nothing (it failed or returned no snapshot)", () => {
    const g = new Generations();
    const before = g.ticket();
    g.actionStarted();
    expect(g.isStale(before)).toBe(false);
  });
});

describe("PollFailures", () => {
  it("reports a failure once until it changes or a poll succeeds", () => {
    const f = new PollFailures();
    expect(f.failed("down")).toBe(true);
    expect(f.failed("down")).toBe(false);
    expect(f.failed("other")).toBe(true);
    f.succeeded();
    expect(f.failed("other")).toBe(true);
  });
});
