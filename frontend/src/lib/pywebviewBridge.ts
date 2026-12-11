// The pages shown in a pywebview window (Precursor Manager, the quick prompt)
// talk to Python only through its js_api bridge. Each call returns a Promise;
// a failure rejects with a user-facing message.

/** Where pywebview injects its bridge (the window, or a stand-in in tests). */
export type PywebviewHost<T> = Pick<EventTarget, "addEventListener" | "removeEventListener"> & {
  pywebview?: { api?: Partial<T> };
};

/** Told the bridge, or null when it hasn't come in time (and again if it comes late). */
export type Listener<T> = (bridge: T | null) => void;

function ready<T>(host: PywebviewHost<T>, probe: keyof T): T | null {
  const api = host.pywebview?.api;
  // pywebview fills `api` method by method before `pywebviewready`.
  return api && typeof api[probe] === "function" ? (api as T) : null;
}

/**
 * Calls `onBridge` with the bridge once pywebview has injected it (its `probe`
 * method is there). After `timeoutMs` without one it calls `onBridge(null)`
 * (the page may have been opened outside its window), but keeps listening: a
 * bridge that comes late (a slow start) still replaces the notice. Returns the
 * unsubscribe.
 */
export function watchPywebview<T>(
  probe: keyof T,
  onBridge: Listener<T>,
  timeoutMs: number,
  host: PywebviewHost<T>,
): () => void {
  const now = ready(host, probe);
  if (now) {
    onBridge(now);
    return () => {};
  }
  const stop = () => {
    clearTimeout(timer);
    host.removeEventListener("pywebviewready", onReady);
  };
  const onReady = () => {
    const bridge = ready(host, probe);
    if (!bridge) return;
    stop();
    onBridge(bridge);
  };
  const timer = setTimeout(() => onBridge(null), timeoutMs);
  host.addEventListener("pywebviewready", onReady);
  return stop;
}

/** The readable sentence of a rejected bridge call. */
export function errorMessage(error: unknown): string {
  const raw =
    error && typeof error === "object" && "message" in error
      ? String((error as { message: unknown }).message)
      : String(error);
  return raw.replace(/^\w*Error:\s*/, "") || "Something went wrong.";
}

/**
 * The page's bridge source: pywebview's (`watch`), or with `?fake` in the URL
 * an in-memory stand-in (`loadFake`), to try the page in a plain browser.
 */
export function bridgeSource<T>(
  watch: (onBridge: Listener<T>) => () => void,
  loadFake: () => Promise<T>,
): (onBridge: Listener<T>) => () => void {
  return (onBridge) => {
    if (!new URLSearchParams(window.location.search).has("fake")) return watch(onBridge);
    let live = true;
    void loadFake().then((bridge) => {
      if (live) onBridge(bridge);
    });
    return () => {
      live = false;
    };
  };
}
