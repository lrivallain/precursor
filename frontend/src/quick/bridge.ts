// The quick prompt page talks to Python only through pywebview's js_api bridge
// (precursor/backend/quick/api.py), which calls the chosen instance's API.
import { watchPywebview, type Listener, type PywebviewHost } from "../lib/pywebviewBridge";

export type Mode = "chat" | "agent";
export type QuickInstanceState = "running" | "stopped" | "error";

export interface QuickInstance {
  name: string;
  /** What to show for it: `default`'s label, else its name. */
  label: string;
  is_default: boolean;
  /** Registry colour; "" when none. */
  color: string;
  state: QuickInstanceState;
}

export interface QuickSnapshot {
  /** `default` first, then the registry's order. */
  instances: QuickInstance[];
  /** The instance and mode the bar opens on: the last ones used. */
  instance: string;
  mode: Mode;
  /** The global shortcut as the OS writes it; "" when it is off. */
  shortcut: string;
  platform: "darwin" | "win32" | "linux";
}

export interface QuickTopic {
  id: number;
  title: string;
}

/** What the bar needs from a running instance; empty while it is stopped. */
export interface InstanceContext {
  running: boolean;
  agents_enabled: boolean;
  topics: QuickTopic[];
}

export interface Sent {
  kind: Mode;
  title: string;
  url: string;
  instance: string;
}

export interface QuickBridge {
  snapshot(): Promise<QuickSnapshot>;
  context(name: string): Promise<InstanceContext>;
  /** Starts a stopped instance first; `open_after` opens the result in the browser. */
  send(name: string, mode: Mode, prompt: string, topic_id: number | null, open_after: boolean): Promise<Sent>;
  /** Hidden until the next shortcut (from the tray), or closed (run on its own). */
  hide(): Promise<null>;
  /** The window follows the page's height. */
  fit(height: number): Promise<null>;
}

export type QuickBridgeListener = Listener<QuickBridge>;

export function watchQuickBridge(
  onBridge: QuickBridgeListener,
  timeoutMs = 3000,
  host: PywebviewHost<QuickBridge> = window as PywebviewHost<QuickBridge>,
): () => void {
  return watchPywebview<QuickBridge>("send", onBridge, timeoutMs, host);
}
