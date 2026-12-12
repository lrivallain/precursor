import type { Settings } from "../../lib/types";

/**
 * The Updates tab's fields: what the menu-bar app checks for, and how loudly.
 * Shared by every instance and set in Precursor Manager, so read-only here.
 */
export interface UpdateSettings {
  update_channel: Settings["update_channel"];
  update_checks_enabled: boolean;
  update_notifications_enabled: boolean;
}

export function pickUpdates(s: Settings): UpdateSettings {
  return {
    update_channel: s.update_channel,
    update_checks_enabled: s.update_checks_enabled,
    update_notifications_enabled: s.update_notifications_enabled,
  };
}

/** The tab's summary, one line per preference. */
export function describeUpdates(u: UpdateSettings): string[] {
  return [
    u.update_channel === "nightly" ? "Channel: Nightly" : "Channel: Releases",
    u.update_checks_enabled ? "Checks for updates every half hour" : "Background checks are off",
    u.update_checks_enabled && u.update_notifications_enabled
      ? "Notifies when an update is available"
      : "No notification: the tray menu shows the update",
  ];
}
