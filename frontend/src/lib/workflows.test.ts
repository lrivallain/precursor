import { describe, expect, it } from "vitest";
import { nextRunLabel } from "./workflows";

// Local times, so the day boundaries hold in any timezone.
const now = new Date(2026, 11, 23, 10, 0).getTime(); // Wed Dec 23, 10:00
const at = (d: Date) => d.toISOString();
const time = (d: Date) => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

describe("nextRunLabel", () => {
  it("is empty without a time", () => {
    expect(nextRunLabel(null, now)).toBe("");
    expect(nextRunLabel("not a date", now)).toBe("");
  });

  it("reads a run that is due or overdue as due now", () => {
    expect(nextRunLabel(at(new Date(now - 5 * 60_000)), now)).toBe("due now");
    expect(nextRunLabel(at(new Date(now + 30_000)), now)).toBe("due now");
  });

  it("counts down within the hour", () => {
    expect(nextRunLabel(at(new Date(now + 12 * 60_000)), now)).toBe("in 12 min");
  });

  it("names the day and time further out", () => {
    const later = new Date(2026, 11, 23, 18, 30);
    expect(nextRunLabel(at(later), now)).toBe(`today at ${time(later)}`);
    const tomorrow = new Date(2026, 11, 24, 9, 0);
    expect(nextRunLabel(at(tomorrow), now)).toBe(`tomorrow at ${time(tomorrow)}`);
    const monday = new Date(2026, 11, 28, 9, 0);
    const weekday = monday.toLocaleDateString(undefined, { weekday: "short" });
    expect(nextRunLabel(at(monday), now)).toBe(`${weekday} at ${time(monday)}`);
    const january = new Date(2027, 0, 5, 9, 0);
    const date = january.toLocaleDateString(undefined, { month: "short", day: "numeric" });
    expect(nextRunLabel(at(january), now)).toBe(`${date} at ${time(january)}`);
  });
});
