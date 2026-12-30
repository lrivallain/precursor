// The Manager page talks to Python only through pywebview's js_api bridge
// (precursor/backend/manager/api.py): no HTTP API, nothing a browser can reach.
// Each call returns a Promise; a failure rejects with a user-facing message.
import { errorMessage, watchPywebview, type Listener, type PywebviewHost } from "../lib/pywebviewBridge";

export type InstanceState = "running" | "stopped" | "error";

export interface InstanceRow {
  /** What commands and the bridge's calls name it by. */
  name: string;
  /** What to show for it: `default`'s label, else its name. */
  label: string;
  is_default: boolean;
  port: number;
  /** Registry colour; "" when none. */
  color: string;
  /** "error": its settings or `.env` can't be read. */
  state: InstanceState;
  error: string | null;
  /** Its process is up, whatever its `.env` says now: what Stop needs. */
  running: boolean;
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
  /** "satellite": lends this machine's tools to a gateway and serves its UI here. */
  role: "full" | "satellite";
  /** A satellite's gateway, and whether its link is up now; null for a full instance. */
  gateway: string | null;
  gateway_connected: boolean | null;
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

/** The quick prompt's global shortcut, and whether the tray registered it. */
export type ShortcutState = "active" | "pending" | "no_tray" | "failed" | "unsupported" | "off";

export interface QuickPromptInfo {
  enabled: boolean;
  /** As saved: "alt+shift+space". */
  shortcut: string;
  /** As the OS writes it: "⌥⇧Space", "Alt+Shift+Space". */
  label: string;
  state: ShortcutState;
  error: string | null;
  /** The instance the bar opens on ("" = the last one used), and the choices. */
  target: string;
  targets: string[];
}

/** What the tray checks for, shared by every instance (one install serves them all). */
export interface UpdateSettingsInfo {
  /** In effect: the saved one, else the one the running build follows. */
  channel: "stable" | "nightly";
  checks_enabled: boolean;
  notifications_enabled: boolean;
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
  quick_prompt(): Promise<QuickPromptInfo>;
  set_quick_prompt(enabled: boolean, shortcut: string, target: string): Promise<QuickPromptInfo>;
  /** A running satellite's own area (what it shares), in a window of its own. */
  manage_sharing(name: string): Promise<null>;
  update_settings(): Promise<UpdateSettingsInfo>;
  set_update_settings(
    channel: UpdateSettingsInfo["channel"],
    checks_enabled: boolean,
    notifications_enabled: boolean,
  ): Promise<UpdateSettingsInfo>;
}

/** Where pywebview injects its bridge (the window, or a stand-in in tests). */
export type BridgeHost = PywebviewHost<ManagerBridge>;

/** Told the bridge, or null when it hasn't come in time (and again if it comes late). */
export type BridgeListener = Listener<ManagerBridge>;

/** The Manager's bridge once pywebview has injected it (see `watchPywebview`). */
export function watchBridge(
  onBridge: BridgeListener,
  timeoutMs = 3000,
  host: BridgeHost = window as BridgeHost,
): () => void {
  return watchPywebview<ManagerBridge>("snapshot", onBridge, timeoutMs, host);
}

export { errorMessage };
