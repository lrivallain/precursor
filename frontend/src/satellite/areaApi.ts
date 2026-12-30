// The satellite area's own API (`/_satellite/api`, served by the satellite on
// localhost). Every change sends the header the area requires of its page.

export interface AreaState {
  name: string;
  gateway: string;
  connected: boolean;
  paused: boolean;
  policy: unknown;
  policy_error: string | null;
  /** The file's version: a save must name the one it started from. */
  policy_version: string;
  policy_file: string;
  gateway_ui: string;
  /** Whether the gateway's UI here may show this page in its Settings. */
  embeddable: boolean;
}

const API = "/_satellite/api";

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: { "Content-Type": "application/json", "X-Satellite-Area": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as { detail?: string };
  if (!response.ok) throw new Error(data.detail || `The satellite answered ${response.status}.`);
  return data as T;
}

export const areaApi = {
  state: () => call<AreaState>("GET", "/state"),
  savePolicy: (policy: unknown, version: string) => call<AreaState>("PUT", "/policy", { policy, version }),
  checkPath: (path: string) => call<{ problem: string | null }>("POST", "/check-path", { path }),
  pause: () => call<AreaState>("POST", "/pause"),
  resume: () => call<AreaState>("POST", "/resume"),
};

/** What Precursor Manager's window adds: the system folder picker. */
export interface NativeBridge {
  pick_folder(): Promise<string | null>;
}
