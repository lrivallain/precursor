import { createContext, useContext, useEffect, useRef, type DependencyList, type EffectCallback } from "react";
import { existingTabsStore } from "./tabsStore";

/** The id of the tab a subtree renders in (components/tabs/TabHost.tsx); null outside tabs. */
export const TabIdContext = createContext<string | null>(null);

// A cleanup that runs while `tabId` still exists and another tab is active is
// `<Activity>` hiding the tab, not an unmount.
function isHiding(tabId: string | null): boolean {
  if (tabId == null) return false;
  const tabs = existingTabsStore();
  return tabs != null && tabs.active().id !== tabId && tabs.tabs().some((t) => t.id === tabId);
}

function sameDeps(a: DependencyList, b: DependencyList): boolean {
  return a.length === b.length && a.every((value, i) => Object.is(value, b[i]));
}

/**
 * `useEffect` for state a tab switch must not touch. `<Activity>` runs a hidden
 * tab's effect cleanups and runs the effects again when it is shown, as for a
 * fresh mount; this effect skips both: its cleanup runs on a deps change, an
 * unmount inside the visible tab or the tab's close, and its setup only when
 * the deps changed since it last ran. Use it for effects that reset, load into
 * or tear down user state (drafts, attachments, editors, pending undos, scroll);
 * keep plain `useEffect` for subscriptions, which should pause while hidden.
 */
export function useKeepAliveEffect(effect: EffectCallback, deps: DependencyList): void {
  const tabId = useContext(TabIdContext);
  const live = useRef<{ deps: DependencyList; cleanup: ReturnType<EffectCallback> } | null>(null);
  useEffect(() => {
    const current = live.current;
    if (!current || !sameDeps(current.deps, deps)) {
      current?.cleanup?.();
      live.current = { deps, cleanup: effect() };
    }
    return () => {
      if (isHiding(tabId)) return;
      const ran = live.current;
      live.current = null;
      ran?.cleanup?.();
    };
    // The caller's deps are the effect's deps.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
