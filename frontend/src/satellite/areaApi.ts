// The satellite's own page's API (`/_satellite/api`, on its own origin). Every
// change sends the header the area requires of its page. Its changes apply
// directly: this page is the satellite's own.
import { satelliteClient } from "../lib/satelliteSettings";

export const areaApi = satelliteClient("/_satellite/api", () => ({ "X-Satellite-Area": "1" }));

/** A change the gateway's UI proposed, as the satellite shows it for approval. */
export interface ProposalView {
  id: string;
  change: {
    paths: { path: string; before: Rights; after: Rights }[];
    limits: { key: string; before: number; after: number }[];
    resume: boolean;
    widening: string[];
  };
}

export interface Rights {
  read: boolean;
  write: boolean;
  commands: boolean;
  agents?: boolean;
}

async function call<T>(method: string, path: string): Promise<T> {
  const response = await fetch(`/_satellite/api${path}`, {
    method,
    headers: { "Content-Type": "application/json", "X-Satellite-Area": "1" },
  });
  const data = (await response.json().catch(() => ({}))) as T & { detail?: string };
  if (!response.ok) throw new Error(data.detail || `The satellite answered ${response.status}.`);
  return data;
}

export const proposalApi = {
  get: (id: string) => call<ProposalView>("GET", `/proposals/${encodeURIComponent(id)}`),
  approve: (id: string) => call<unknown>("POST", `/proposals/${encodeURIComponent(id)}/approve`),
  reject: (id: string) => call<unknown>("POST", `/proposals/${encodeURIComponent(id)}/reject`),
};

/** What Precursor Manager's window adds: the system folder picker. */
export interface NativeBridge {
  pick_folder(): Promise<string | null>;
}
