import { useEffect } from "react";
import { Laptop } from "lucide-react";
import { satelliteListStore, useSatellites } from "../lib/satelliteFiles";
import { useTabInterval } from "../lib/useTabInterval";

/** The Satellites group of Files: each one's shared folders, while it is connected. */
export function SatelliteList({
  active,
  onSelect,
}: {
  active: string | null;
  onSelect: (name: string) => void;
}) {
  const satellites = useSatellites();
  useEffect(() => void satelliteListStore.load(), []);
  // No event says a satellite came or went: asked again while Files is on screen.
  useTabInterval(() => void satelliteListStore.load(), 30_000);
  if (satellites.length === 0) return null;
  return (
    <div className="mt-3">
      <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wide text-muted">
        Satellites
      </div>
      <ul className="space-y-0.5">
        {satellites.map((s) => (
          <li key={s.name}>
            <button
              type="button"
              disabled={!s.online && active !== s.name}
              onClick={() => onSelect(s.name)}
              className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm disabled:opacity-50 ${
                active === s.name ? "section-selected" : "hover:bg-surface"
              }`}
              data-tooltip={s.online ? `${s.name}'s shared folders, read only` : `${s.name} is offline`}
            >
              <Laptop size={14} className="shrink-0 text-muted" aria-hidden="true" />
              <span className="flex-1 truncate">
                {s.name}
                <span className="sr-only">{s.online ? ", connected" : ", offline"}</span>
              </span>
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${s.online ? "bg-emerald-500" : "bg-muted"}`}
                aria-hidden="true"
              />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
