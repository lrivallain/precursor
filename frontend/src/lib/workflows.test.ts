import { describe, expect, it } from "vitest";
import { nextRunLabel, stepState, traceIsDone, traceMeta, waitingDetail } from "./workflows";
import type { Workflow, WorkflowRun, WorkflowRunStep, WorkflowStep } from "./types";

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

describe("a step waiting for a satellite", () => {
  const step = {
    status: "waiting",
    waiting_for: "mac",
    waiting_until: "2026-12-30T14:05:00Z",
  } as WorkflowRunStep;

  it("reads as waiting, not done, and names the satellite", () => {
    expect(traceMeta("waiting").label).toBe("Waiting");
    expect(traceIsDone(step)).toBe(false);
    expect(waitingDetail(step)).toMatch(/^for mac · until /);
    expect(waitingDetail({ ...step, waiting_until: null })).toBe("for mac");
    expect(waitingDetail({ ...step, status: "running" })).toBeNull();
  });

  it("dates a deadline that isn't today", () => {
    // "Today" is the deadline's own local day, whatever the time zone.
    const today = new Date(step.waiting_until as string);
    expect(waitingDetail(step, today)).not.toMatch(/\d{4}|\//);
    const later = { ...step, waiting_until: "2027-01-02T14:05:00Z" };
    expect(waitingDetail(later, today)).toMatch(/until .*(2027|\/).* /);
  });

  it("is where the run sits on the board", () => {
    const run = { step_runs: [{ ...step, position: 0, replay: false }] } as unknown as WorkflowRun;
    const wfStep = { position: 0 } as WorkflowStep;
    expect(stepState({} as Workflow, wfStep, run)).toBe("active");
  });
});
