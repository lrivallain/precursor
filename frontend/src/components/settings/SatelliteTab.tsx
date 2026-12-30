import { ExternalLink } from "lucide-react";
import { useSatelliteHere } from "../../lib/satelliteProbe";

/**
 * This satellite's own area, shown inside Settings. The frame's page and its
 * API are served by the satellite itself, on its own origin: this window only
 * shows it (ADR-0003 §16). Where the satellite can't allow the frame (its UI
 * bound to IPv6), it is a link instead.
 */
export function SatelliteTab() {
  const here = useSatelliteHere();
  if (!here) return <p className="text-sm text-muted">This window doesn't run through a satellite.</p>;
  const open = (
    <a className="inline-flex items-center gap-1 text-xs underline" href={here.area} target="_blank" rel="noopener noreferrer">
      <ExternalLink size={12} aria-hidden />
      Open in its own window
    </a>
  );
  if (!here.embeddable) {
    return (
      <div className="space-y-2 text-sm">
        <p>{here.satellite}&apos;s settings open in a window of their own.</p>
        {open}
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col gap-2">
      <div className="flex items-center justify-between gap-2 text-xs text-muted">
        <span>Served by {here.satellite} itself: what it shares is decided on this machine.</span>
        {open}
      </div>
      <iframe
        title={`${here.satellite}: this satellite's settings`}
        src={here.area}
        className="min-h-[520px] w-full flex-1 rounded border border-border bg-bg"
      />
    </div>
  );
}
