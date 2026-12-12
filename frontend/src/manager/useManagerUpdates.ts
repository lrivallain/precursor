// The update preferences as the Manager shows them. Read when the window opens,
// and again each time the dialog opens: only a save here changes them, but a
// failed read must not leave the button dead.
import { useCallback, useEffect, useState } from "react";
import { errorMessage, type ManagerBridge, type UpdateSettingsInfo } from "./bridge";

export function useManagerUpdates(bridge: ManagerBridge, onError: (message: string) => void) {
  const [info, setInfo] = useState<UpdateSettingsInfo | null>(null);
  const refresh = useCallback(() => {
    // Cleared first: the dialog's form starts from what it is given, so it
    // must not mount on values the read is about to replace.
    setInfo(null);
    bridge.update_settings().then(setInfo, (e: unknown) => onError(`Couldn’t read the update settings: ${errorMessage(e)}`));
  }, [bridge, onError]);
  useEffect(refresh, [refresh]);
  const save = useCallback(
    async (next: UpdateSettingsInfo) =>
      setInfo(await bridge.set_update_settings(next.channel, next.checks_enabled, next.notifications_enabled)),
    [bridge],
  );
  return { info, refresh, save };
}

/** The sidebar's short label for the channel in effect. */
export function channelLabel(info: UpdateSettingsInfo | null): string {
  if (!info) return "";
  return info.channel === "nightly" ? "Nightly" : "Releases";
}
