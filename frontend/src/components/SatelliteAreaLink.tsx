import { Satellite } from "lucide-react";
import { useContext } from "react";
import { useSatelliteHere } from "../lib/satelliteProbe";
import { ShellContext } from "./shell/shellContext";

/**
 * "This satellite" in the persona menu: opens Settings on the satellite's own
 * area (ADR-0003 §16). Shown only on a page that runs through a satellite.
 */
export function SatelliteAreaLink({ className, onDone }: { className: string; onDone?: () => void }) {
  const here = useSatelliteHere();
  const shell = useContext(ShellContext);
  if (!here || !shell) return null;
  return (
    <button
      type="button"
      role="menuitem"
      className={className}
      aria-label="This satellite"
      data-tooltip={`What ${here.satellite} shares with this gateway`}
      onClick={() => {
        onDone?.();
        shell.openSettings("satellite");
      }}
    >
      <Satellite size={14} className="text-muted" />
      <span>This satellite</span>
    </button>
  );
}
