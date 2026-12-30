import { Satellite } from "lucide-react";
import { useSatelliteHere } from "../lib/satelliteProbe";

/**
 * "This satellite": where this machine's satellite manages what it shares.
 * Shown only on a page that runs through a satellite; it opens the area the
 * satellite serves itself (ADR-0003 §16), never a page of the gateway.
 */
export function SatelliteAreaLink({ className }: { className: string }) {
  const here = useSatelliteHere();
  if (!here) return null;
  return (
    <a
      href={here.area}
      target="_blank"
      rel="noopener noreferrer"
      role="menuitem"
      className={className}
      data-tooltip={`What ${here.satellite} shares with this gateway`}
    >
      <Satellite size={14} className="text-muted" />
      <span>This satellite</span>
    </a>
  );
}
