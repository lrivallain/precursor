// A satellite's settings, as both of its surfaces read and change them
// (ADR-0003 §16, #726): its own page (`/_satellite/api`, on its own origin)
// and the gateway UI's native tab (`/_satellite-api`, answered by the
// satellite's proxy on the UI's origin). Only the latter can get a proposal
// back: a change that widens what is shared waits for approval on the
// satellite's own page.

export interface SatelliteState {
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
}

/** A change that widens: applied once approved on the satellite's own page. */
export interface Proposal {
  proposal: string;
  confirm_url: string | null;
}

export type ChangeResult = { state: SatelliteState; proposal: Proposal | null };

export type ProposalStatus = "pending" | "approved" | "rejected" | "gone";

export interface SatelliteClient {
  state(): Promise<SatelliteState>;
  savePolicy(policy: unknown, version: string): Promise<ChangeResult>;
  checkPath(path: string): Promise<{ problem: string | null }>;
  pause(): Promise<ChangeResult>;
  resume(): Promise<ChangeResult>;
  status?(proposal: string): Promise<{ status: ProposalStatus }>;
}

/** A client over `base` (`/_satellite/api` or `/_satellite-api`), sending `headers` on every call. */
export function satelliteClient(base: string, headers: () => Record<string, string>): SatelliteClient {
  async function call<T>(method: string, path: string, body?: unknown): Promise<{ status: number; data: T }> {
    const response = await fetch(`${base}${path}`, {
      method,
      headers: { "Content-Type": "application/json", ...headers() },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = (await response.json().catch(() => ({}))) as T & { detail?: string };
    if (!response.ok) throw new Error(data.detail || `The satellite answered ${response.status}.`);
    return { status: response.status, data };
  }
  const change = async (method: string, path: string, body?: unknown): Promise<ChangeResult> => {
    const { status, data } = await call<SatelliteState & Partial<Proposal>>(method, path, body);
    const proposal =
      status === 202 && data.proposal ? { proposal: data.proposal, confirm_url: data.confirm_url ?? null } : null;
    return { state: data, proposal };
  };
  return {
    state: async () => (await call<SatelliteState>("GET", "/state")).data,
    savePolicy: (policy, version) => change("PUT", "/policy", { policy, version }),
    checkPath: async (path) => (await call<{ problem: string | null }>("POST", "/check-path", { path })).data,
    pause: () => change("POST", "/pause"),
    resume: () => change("POST", "/resume"),
    status: async (proposal) =>
      (await call<{ status: ProposalStatus }>("GET", `/proposals/${encodeURIComponent(proposal)}/status`)).data,
  };
}
