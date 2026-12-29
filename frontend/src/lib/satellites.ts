// Satellites in the Remote access dialog (ADR-0003, issue #701): machines that
// lend this gateway their tools. Pure helpers, no React.
import type { SetupCommand } from "./mobileAccess";
import type { RemoteSession, SatellitePairing } from "./remoteAccessApi";

/** Also its MCP server name, so its tools read `name__tool` (same rule as the backend). */
export const SATELLITE_NAME = /^[a-z0-9][a-z0-9-]{0,31}$/;

// Instance names Precursor keeps for itself (`instances._RESERVED` and `default`).
const RESERVED = new Set(["default", "tray"]);

/** Phones and browsers apart from satellites: they are listed and counted apart. */
export function splitSessions(sessions: RemoteSession[]): {
  devices: RemoteSession[];
  satellites: RemoteSession[];
} {
  return {
    devices: sessions.filter((s) => s.kind !== "satellite"),
    satellites: sessions.filter((s) => s.kind === "satellite"),
  };
}

/** Why `name` can't be used, or null. A paired satellite's name pairs it again. */
export function satelliteNameProblem(name: string): string | null {
  if (!name) return "Give it a name.";
  if (!SATELLITE_NAME.test(name)) return "Lowercase letters, digits and dashes, such as laptop.";
  if (RESERVED.has(name)) return `“${name}” is taken by Precursor itself; pick another name.`;
  return null;
}

/** What to run on the satellite's machine, in order. */
export function satelliteCommands(pairing: SatellitePairing): SetupCommand[] {
  const [add, pair] = pairing.commands;
  return [
    { os: "1. Add", command: add },
    { os: "2. Pair", command: pair },
    { os: "3. Run", command: `precursor --instance ${pairing.name} satellite run` },
  ];
}
