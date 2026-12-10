// The Manager page talks to Python only through pywebview's js_api bridge
// (precursor/backend/manager/api.py): no HTTP API, nothing a browser can reach.
// Each call returns a Promise; a failure rejects with a user-facing message.

export type InstanceState = "running" | "stopped" | "error";

export interface InstanceRow {
  name: string;
  is_default: boolean;
  port: number;
  /** Registry colour; "" when none (always "" for `default`). */
  color: string;
  /** "error": its settings or `.env` can't be read. */
  state: InstanceState;
  error: string | null;
  /** When running. */
  url: string | null;
  /** The running build; "" when unknown or stopped. */
  version: string;
  data_dir: string;
  env_file: string;
  log_file: string | null;
  /** A login item (autostart) is installed. */
  login_item: boolean;
  /** Removing it with its data would really delete its directory. */
  deletable_data: boolean;
}

export interface Snapshot {
  /** `default` first, then the registry's order. */
  instances: InstanceRow[];
  named_colors: Record<string, string>;
  /** The next free port for "Add" (0 when none was found). */
  suggested_port: number;
  /** The Manager's own version. */
  version: string;
}

export interface LogTail {
  path: string | null;
  lines: string[];
}

export interface ManagerBridge {
  snapshot(): Promise<Snapshot>;
  add(name: string, port: number | null, color: string): Promise<Snapshot>;
  rename(old: string, name: string): Promise<Snapshot>;
  /** "" clears it. */
  set_color(name: string, color: string): Promise<Snapshot>;
  remove(name: string, delete_data: boolean): Promise<Snapshot>;
  start(name: string): Promise<Snapshot>;
  stop(name: string): Promise<Snapshot>;
  restart(name: string): Promise<Snapshot>;
  start_all(): Promise<Snapshot>;
  stop_all(): Promise<Snapshot>;
  set_login_item(name: string, enabled: boolean): Promise<Snapshot>;
  open(name: string): Promise<null>;
  reveal(name: string): Promise<null>;
  open_log(name: string): Promise<null>;
  edit_env(name: string): Promise<null>;
  log_tail(name: string, lines: number): Promise<LogTail>;
}

/** Where pywebview injects its bridge (the window, or a stand-in in tests). */
export type BridgeHost = Pick<EventTarget, "addEventListener" | "removeEventListener"> & {
  pywebview?: { api?: Partial<ManagerBridge> };
};

function ready(host: BridgeHost): ManagerBridge | null {
  const api = host.pywebview?.api;
  // pywebview fills `api` method by method before `pywebviewready`.
  return api && typeof api.snapshot === "function" ? (api as ManagerBridge) : null;
}

/** Told the bridge, or null when it hasn't come in time (and again if it comes late). */
export type BridgeListener = (bridge: ManagerBridge | null) => void;

/**
 * Calls `onBridge` with the bridge once pywebview has injected it. After
 * `timeoutMs` without one it calls `onBridge(null)` (the page may have been
 * opened outside the Manager's window), but keeps listening: a bridge that
 * comes late (a slow start) still replaces the notice. Returns the unsubscribe.
 */
export function watchBridge(
  onBridge: BridgeListener,
  timeoutMs = 3000,
  host: BridgeHost = window as BridgeHost,
): () => void {
  const now = ready(host);
  if (now) {
    onBridge(now);
    return () => {};
  }
  const stop = () => {
    clearTimeout(timer);
    host.removeEventListener("pywebviewready", onReady);
  };
  const onReady = () => {
    const bridge = ready(host);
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
