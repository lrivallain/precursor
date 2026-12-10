// The rules of instances.validate_name, so a name is checked as it is typed.
// The backend checks again; this only saves a round trip.
import { isHexColor } from "../lib/instanceIdentity";

const NAME = /^[a-z0-9][a-z0-9-]{0,31}$/;
// instances._RESERVED: the tray's own login item.
const RESERVED = new Set(["tray"]);
// instances._MAX_PORT; `add` accepts any port from 1.
const MAX_PORT = 65535;

/** Why `name` can't be used (with `old` being renamed), or "" when it can. */
export function nameProblem(name: string, taken: Iterable<string>, old?: string): string {
  if (!name) return "Give it a name.";
  if (name === "default") return "“default” is the built-in instance.";
  if (RESERVED.has(name)) return `“${name}” is reserved; choose another name.`;
  if (!NAME.test(name)) return "Use 1–32 lowercase letters, digits or dashes.";
  if (name !== old && [...taken].includes(name)) return `“${name}” already exists.`;
  return "";
}

/** `value` as a colour to save (lowercase hex), or null when it isn't one. */
export function parseHex(value: string): string | null {
  const v = value.trim();
  return isHexColor(v) ? v.toLowerCase() : null;
}

/** Why `value` can't be a port, or "" (empty means "pick one"). */
export function portProblem(value: string): string {
  if (!value.trim()) return "";
  const port = Number(value);
  return Number.isInteger(port) && port >= 1 && port <= MAX_PORT ? "" : `A port from 1 to ${MAX_PORT}.`;
}

/** A named colour no instance uses yet, for a new one (the first otherwise). */
export function freshColor(named: Record<string, string>, used: Iterable<string>): string {
  const colors = Object.values(named);
  const taken = new Set([...used].map((c) => c.toLowerCase()));
  return colors.find((c) => !taken.has(c.toLowerCase())) ?? colors[0] ?? "";
}
