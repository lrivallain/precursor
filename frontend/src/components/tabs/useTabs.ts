import { useEffect } from "react";
import { useStoreVersion } from "../../lib/externalStore";
import { getTabsStore, type TabsStore } from "../../lib/tabsStore";

/** The window's tabs; re-renders on every change. */
export function useTabs(): TabsStore {
  const store = getTabsStore();
  useStoreVersion(store);
  return store;
}

/** An in-app URL from a link's href, or null for another origin, the API or a download. */
export function inAppUrl(href: string | null): string | null {
  if (!href) return null;
  let url: URL;
  try {
    url = new URL(href, window.location.href);
  } catch {
    return null;
  }
  if (url.origin !== window.location.origin) return null;
  if (/^\/(api|docs|assets)(\/|$)/.test(url.pathname)) return null;
  return url.pathname + url.search + url.hash;
}

/** ⌘-click, Ctrl-click or a middle click: open in a background tab. */
export function wantsNewTab(e: { metaKey: boolean; ctrlKey: boolean; button: number }): boolean {
  return e.button === 1 || (e.button === 0 && (e.metaKey || e.ctrlKey));
}

// ⌘-click or middle click on an in-app link opens a background tab instead of
// a browser tab. Captured at the window so every link (messages, canvases,
// panels) gets it.
function onLinkClick(e: MouseEvent): void {
  if (e.defaultPrevented || !wantsNewTab(e) || e.shiftKey || e.altKey) return;
  const anchor = (e.target as Element | null)?.closest?.("a[href]");
  if (!anchor || anchor.getAttribute("target") === "_blank" || anchor.hasAttribute("download")) return;
  const url = inAppUrl(anchor.getAttribute("href"));
  if (!url) return;
  e.preventDefault();
  e.stopPropagation();
  getTabsStore().open(url, { background: true });
}

/**
 * Tie the tabs to the window, once (the app shell): Back/Forward, a hash typed
 * in the address bar, the snapshot left for the next window, the modified
 * link clicks, and the mounted-tabs cap from the settings.
 */
export function useTabsWindowSync(maxMounted: number | undefined): void {
  useEffect(() => {
    const store = getTabsStore();
    const onPop = (e: PopStateEvent) => {
      const pos = (e.state as { precursorPos?: unknown } | null)?.precursorPos;
      store.onPopState(typeof pos === "number" ? pos : null);
    };
    const onHash = () => store.onExternalChange();
    const onHide = () => store.snapshot();
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onHash);
    window.addEventListener("pagehide", onHide);
    window.addEventListener("click", onLinkClick, true);
    window.addEventListener("auxclick", onLinkClick, true);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("pagehide", onHide);
      window.removeEventListener("click", onLinkClick, true);
      window.removeEventListener("auxclick", onLinkClick, true);
    };
  }, []);
  useEffect(() => {
    if (maxMounted) getTabsStore().setMaxMounted(maxMounted);
  }, [maxMounted]);
}
