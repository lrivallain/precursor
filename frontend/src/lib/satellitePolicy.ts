// The satellite's policy as its area edits it: pure helpers, no React.

export interface Root {
  path: string;
  write: boolean;
  commands: boolean;
  /** An agent (the Copilot CLI) may run in this folder. */
  agents: boolean;
}

export interface Policy {
  roots: Root[];
  command_timeout_seconds: number;
  max_read_bytes: number;
  max_write_bytes: number;
}

/** Each limit's range, as `policy.py` checks it. */
export const LIMITS = {
  command_timeout_seconds: { label: "Longest command (seconds)", min: 1, max: 3600, fallback: 120 },
  max_read_bytes: { label: "Largest read (bytes)", min: 1_000, max: 5_000_000, fallback: 1_000_000 },
  max_write_bytes: { label: "Largest write (bytes)", min: 1_000, max: 5_000_000, fallback: 1_000_000 },
} as const;

export type LimitKey = keyof typeof LIMITS;

function asNumber(value: unknown, key: LimitKey): number {
  return typeof value === "number" && Number.isInteger(value) ? value : LIMITS[key].fallback;
}

/** What the editor starts from, whatever the file held (it may be broken). */
export function toPolicy(raw: unknown): Policy {
  const obj = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const roots = Array.isArray(obj.roots) ? obj.roots : [];
  return {
    roots: roots
      .filter((r): r is Record<string, unknown> => !!r && typeof r === "object")
      .map((r) => ({
        path: String(r.path ?? ""),
        write: r.write === true,
        commands: r.commands === true,
        agents: r.agents === true,
      })),
    command_timeout_seconds: asNumber(obj.command_timeout_seconds, "command_timeout_seconds"),
    max_read_bytes: asNumber(obj.max_read_bytes, "max_read_bytes"),
    max_write_bytes: asNumber(obj.max_write_bytes, "max_write_bytes"),
  };
}

/** Why a limit can't be saved, or null. */
export function limitProblem(key: LimitKey, value: number): string | null {
  const { min, max } = LIMITS[key];
  return Number.isInteger(value) && value >= min && value <= max ? null : `From ${min} to ${max}.`;
}

export function addRoot(policy: Policy, path: string): Policy {
  const clean = path.trim();
  if (!clean || policy.roots.some((r) => r.path === clean)) return policy;
  return { ...policy, roots: [...policy.roots, { path: clean, write: false, commands: false, agents: false }] };
}

export function updateRoot(policy: Policy, index: number, change: Partial<Root>): Policy {
  return { ...policy, roots: policy.roots.map((r, i) => (i === index ? { ...r, ...change } : r)) };
}

export function removeRoot(policy: Policy, index: number): Policy {
  return { ...policy, roots: policy.roots.filter((_, i) => i !== index) };
}

/** Saving would stop sharing every folder that is shared now. */
export function removesEverything(saved: Policy, draft: Policy): boolean {
  return saved.roots.length > 0 && draft.roots.length === 0;
}

export function samePolicy(a: Policy, b: Policy): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}
