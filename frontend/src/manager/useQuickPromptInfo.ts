// The quick prompt's shortcut as the Manager shows it, kept current: the tray
// picks a change up on its next poll, so "pending" turns "active" by itself.
import { useCallback, useEffect, useState } from "react";
import type { ManagerBridge, QuickPromptInfo } from "./bridge";

const POLL_MS = 3_000;

export function useQuickPromptInfo(bridge: ManagerBridge) {
  const [info, setInfo] = useState<QuickPromptInfo | null>(null);
  const refresh = useCallback(() => {
    bridge.quick_prompt().then(setInfo, () => {});
  }, [bridge]);
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [refresh]);
  const save = useCallback(
    async (enabled: boolean, shortcut: string, target: string) =>
      setInfo(await bridge.set_quick_prompt(enabled, shortcut, target)),
    [bridge],
  );
  return { info, save };
}

/** One line on where the shortcut stands, or "" when there is nothing to say. */
export function shortcutStatus(info: QuickPromptInfo): string {
  switch (info.state) {
    case "active":
      return `${info.label} opens the quick prompt from any app.`;
    case "pending":
      return "Saved: the tray picks it up in a few seconds.";
    case "no_tray":
      return "The tray isn’t running: start it (`precursor tray`) for the shortcut to work.";
    case "failed":
    case "unsupported":
      return info.error ?? "";
    case "off":
      return "Off: open the quick prompt from the tray menu instead.";
  }
}
