/** Where an agent runs (#703): this gateway, or a satellite and a folder there. */

export interface RunOn {
  satellite: string | null;
  folder: string | null;
}

export const ON_GATEWAY: RunOn = { satellite: null, folder: null };

/** Where an agent (or a workflow step) runs, as the API sends it. */
export interface HostFields {
  satellite?: string | null;
  satellite_folder?: string | null;
}

export function runOnOf(row: HostFields): RunOn {
  return {
    satellite: row.satellite ?? null,
    folder: row.satellite_folder ?? null,
  };
}

/** The "Run on" select's value for the gateway: no satellite name is empty. */
export const GATEWAY_VALUE = "";

interface SatelliteChoice {
  name: string;
  online: boolean;
  agents?: boolean;
}

interface RootChoice {
  path: string;
  agents?: boolean;
}

export interface RunOnOption {
  value: string;
  label: string;
  disabled?: boolean;
}

/** The gateway, then the satellites that can run agents now; the current one
 *  stays listed (marked) when it can't, so the form never hides its value. */
export function runOnOptions(
  satellites: readonly SatelliteChoice[],
  current: string | null,
  gatewayLabel = "This gateway",
): RunOnOption[] {
  const options: RunOnOption[] = [{ value: GATEWAY_VALUE, label: gatewayLabel }];
  for (const s of satellites) {
    if (s.agents) options.push({ value: s.name, label: s.name });
    else if (s.name === current)
      options.push({
        value: s.name,
        label: `${s.name} (${s.online ? "no Copilot CLI" : "offline"})`,
      });
  }
  if (current && !options.some((o) => o.value === current))
    options.push({ value: current, label: `${current} (not paired)` });
  return options;
}

/** The folders a satellite lets agents run in (its roots with Agents on). */
export function agentFolders(roots: readonly RootChoice[]): string[] {
  return roots.filter((r) => r.agents).map((r) => r.path);
}

/** Absolute on the satellite: `/…`, a Windows drive or a UNC share. No `~`, no relative path. */
export function isAbsolutePath(path: string): boolean {
  return path.startsWith("/") || path.startsWith("\\\\") || /^[A-Za-z]:[\\/]/.test(path);
}

/** Inside one of ``folders`` (or one of them), whatever the satellite's separator. */
export function inFolders(path: string, folders: readonly string[]): boolean {
  const norm = (p: string) => p.replace(/\\/g, "/").replace(/\/+$/, "");
  const target = norm(path);
  return folders.some((f) => {
    const root = norm(f);
    return target === root || target.startsWith(`${root}/`);
  });
}

/** Why ``value`` can't be saved, or ``null``. ``folders`` is ``null`` while unknown. */
export function runOnError(value: RunOn, folders: readonly string[] | null): string | null {
  if (!value.satellite) return null;
  const folder = value.folder?.trim() ?? "";
  if (!folder) return "Choose the folder it works in on the satellite.";
  if (!isAbsolutePath(folder)) return "The folder must be an absolute path on the satellite.";
  if (folders !== null && !inFolders(folder, folders))
    return "That folder isn't in one the satellite lets agents run in.";
  return null;
}

/** "on mac · /Users/me/x", or ``null`` on the gateway. */
export function runOnLabel(value: RunOn): string | null {
  if (!value.satellite) return null;
  return value.folder ? `on ${value.satellite} · ${value.folder}` : `on ${value.satellite}`;
}
