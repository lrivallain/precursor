import { useEffect, useRef } from "react";
import { useIsVisibleTab } from "./tabContext";

/**
 * Run `fn` every `ms` while `enabled` and this view's tab is on screen: a
 * hidden tab's timers pause (its event bus and streams keep running). When
 * the tab is shown again, `fn` runs once at once, then on the interval.
 */
export function useTabInterval(fn: () => void, ms: number, enabled = true): void {
  const tabActive = useIsVisibleTab();
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const wasHidden = useRef(false);
  useEffect(() => {
    if (!tabActive) wasHidden.current = true;
    if (!enabled || !tabActive) return;
    if (wasHidden.current) fnRef.current();
    wasHidden.current = false;
    const timer = window.setInterval(() => fnRef.current(), ms);
    return () => window.clearInterval(timer);
  }, [ms, enabled, tabActive]);
}
