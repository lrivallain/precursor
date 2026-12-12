import { describe, expect, it } from "vitest";
import { describeUpdates, type UpdateSettings } from "./updateSettings";

const base: UpdateSettings = {
  update_channel: "stable",
  update_checks_enabled: true,
  update_notifications_enabled: false,
};

describe("describeUpdates", () => {
  it("names the channel and how loudly updates are announced", () => {
    expect(describeUpdates(base)).toEqual([
      "Channel: Releases",
      "Checks for updates every half hour",
      "No notification: the tray menu shows the update",
    ]);
    expect(describeUpdates({ ...base, update_channel: "nightly", update_notifications_enabled: true })).toEqual([
      "Channel: Nightly",
      "Checks for updates every half hour",
      "Notifies when an update is available",
    ]);
  });

  it("never claims a notification while checks are off", () => {
    expect(describeUpdates({ ...base, update_checks_enabled: false, update_notifications_enabled: true })).toEqual([
      "Channel: Releases",
      "Background checks are off",
      "No notification: the tray menu shows the update",
    ]);
  });
});
