// Whether this page runs through a satellite (ADR-0003 §16), and where its own
// area is. Only a satellite's proxy answers the probe; the gateway itself has
// no such path. One request per window.
import { useEffect, useState, useSyncExternalStore } from "react";
import { Emitter } from "./externalStore";

export interface SatelliteHere {
  satellite: string;
  /** The satellite's own area, on its own origin (http://[::1]:<port>/_satellite/). */
  area: string;
  /** Whether this page may show the area in a frame (Settings); else it links to it. */
  embeddable: boolean;
}

export const PROBE_PATH = "/_satellite-probe";
/** The message the area, framed in Settings, sends about its unsaved edits. */
export const SATELLITE_DIRTY = "precursor:satellite-dirty";

/** Whether `event` is the area's own word on its unsaved edits; null if it isn't. */
export function dirtyFromMessage(event: { origin: string; data: unknown }, area: string): boolean | null {
  if (event.origin !== new URL(area).origin) return null;
  const data = event.data as { type?: unknown; dirty?: unknown } | null;
  if (!data || data.type !== SATELLITE_DIRTY || typeof data.dirty !== "boolean") return null;
  return data.dirty;
}

/** The satellite area's unsaved edits, as the framed area reports them. */
export function useSatelliteDirty(here: SatelliteHere | null): boolean {
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (!here) return;
    const onMessage = (event: MessageEvent) => {
      const said = dirtyFromMessage(event, here.area);
      if (said !== null) setDirty(said);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [here]);
  return dirty;
}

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
