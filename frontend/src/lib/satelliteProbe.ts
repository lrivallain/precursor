// Whether this page runs through a satellite (ADR-0003 §16), and where its own
// area is. Only a satellite's proxy answers the probe; the gateway itself has
// no such path. One request per window.
import { useEffect, useSyncExternalStore } from "react";
import { Emitter } from "./externalStore";

export interface SatelliteHere {
  satellite: string;
  /** The satellite's own area, on its own origin (http://[::1]:<port>/_satellite/). */
  area: string;
  /** Whether this page may show the area in a frame (Settings); else it links to it. */
  embeddable: boolean;
}

export const PROBE_PATH = "/_satellite-probe";

/** The probe's answer if it is one; anything else (an SPA page, an error) is null. */
export function parseProbe(raw: unknown): SatelliteHere | null {
  if (!raw || typeof raw !== "object") return null;
  const { satellite, area, embeddable } = raw as Record<string, unknown>;
  if (typeof satellite !== "string" || typeof area !== "string") return null;
  // Loopback only, on the other family than this page (ADR-0003 §16).
  return /^http:\/\/(\[::1\]|127\.0\.0\.1):\d+\/_satellite\/$/.test(area)
    ? { satellite, area, embeddable: embeddable === true }
    : null;
}

const changed = new Emitter();
let known: SatelliteHere | null = null;
let started = false;

function probe(): void {
  if (started) return;
  started = true;
  fetch(PROBE_PATH, { headers: { Accept: "application/json" } })
    .then((r) => (r.ok && r.headers.get("content-type")?.includes("application/json") ? r.json() : null))
    .then((raw: unknown) => {
      known = parseProbe(raw);
      if (known) changed.emit();
    })
    .catch(() => {
      started = false; // a network blip: the next mount asks again
    });
}

/** The satellite this page runs through, or null (not one, or not known yet). */
export function useSatelliteHere(): SatelliteHere | null {
  useEffect(probe, []);
  return useSyncExternalStore(changed.subscribe, () => known, () => null);
}
