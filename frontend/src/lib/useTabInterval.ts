import { useEffect, useRef } from "react";
import { useIsActiveTab } from "./tabContext";

/**
 * Run `fn` every `ms` while `enabled` and this view's tab is on screen: a
 * hidden tab's timers pause (its event bus and streams keep running).
 */
export function useTabInterval(fn: () => void, ms: number, enabled = true): void {
  const tabActive = useIsActiveTab();
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    if (!enabled || !tabActive) return;
    const timer = window.setInterval(() => fnRef.current(), ms);
    return () => window.clearInterval(timer);
  }, [ms, enabled, tabActive]);
}
