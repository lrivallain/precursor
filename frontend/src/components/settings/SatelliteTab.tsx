import { ExternalLink } from "lucide-react";
import { useEffect } from "react";
import { CLIENT_ID } from "../../lib/clientId";
import { useSatelliteHere } from "../../lib/satelliteProbe";
import { satelliteClient } from "../../lib/satelliteSettings";
import { useSatelliteSettings } from "../../lib/useSatelliteSettings";
import { SatelliteEditor } from "../satellite/SatelliteEditor";

// The satellite's settings on this window's origin, answered by its proxy
// (never the gateway). Narrowing applies at once; widening waits for approval
// in the satellite's own window (ADR-0003 §16, #726).
const localClient = satelliteClient("/_satellite-api", () => ({ "X-Client-Id": CLIENT_ID }));

/** Settings → This satellite: a native tab, shown only through a satellite. */
export function SatelliteTab({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const here = useSatelliteHere();
  const view = useSatelliteSettings(localClient);
  useEffect(() => onDirty(view.changed), [onDirty, view.changed]);
  if (!here) return <p className="text-sm text-muted">This window doesn&apos;t run through a satellite.</p>;
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2 text-xs text-muted">
        <span>What {here.satellite} shares is decided on this machine: sharing more asks you there.</span>
        {here.area && (
          <a className="inline-flex items-center gap-1 underline" href={here.area} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={12} aria-hidden />
            Open on this machine
          </a>
        )}
      </div>
      {view.state && new URL(view.state.gateway_ui).origin !== window.location.origin ? (
        <p className="text-sm">
          This window is open as {window.location.host}: to change what {here.satellite} shares, open it at{" "}
          <a className="underline" href={view.state.gateway_ui}>
            {view.state.gateway_ui}
          </a>
          .
        </p>
      ) : (
        <SatelliteEditor view={view} />
      )}
    </div>
  );
}
