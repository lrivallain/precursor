import { useEffect, useState } from "react";

import { agentFolders } from "./runOn";
import { useTabInterval } from "./useTabInterval";
import {
  satelliteFilesApi,
  satelliteListStore,
  useSatellites,
  type SatelliteFilesItem,
} from "./satelliteFiles";

export interface RunOnChoices {
  satellites: SatelliteFilesItem[];
  /** The folders the chosen satellite lets agents run in; ``null`` while unknown. */
  folders: string[] | null;
  /** Why they couldn't be listed (offline, refused). */
  foldersError: string | null;
}

/** The satellites a "Run on" picker offers, and the chosen one's agent folders. */
export function useRunOnChoices(satellite: string | null): RunOnChoices {
  const satellites = useSatellites();
  const [folders, setFolders] = useState<{
    of: string;
    paths: string[] | null;
    error: string | null;
  } | null>(null);

  useEffect(() => void satelliteListStore.load(), []);
  // Satellites come and go while a form stays open: keep the list current.
  useTabInterval(() => void satelliteListStore.load(), 30_000);

  useEffect(() => {
    if (!satellite) return;
    let live = true;
    satelliteFilesApi
      .roots(satellite)
      .then(
        (answer) =>
          live &&
          setFolders({
            of: satellite,
            paths: agentFolders(answer.roots),
            error: null,
          }),
      )
      .catch((err: unknown) => {
        const error = err instanceof Error ? err.message : "Its folders couldn't be listed.";
        if (live) setFolders({ of: satellite, paths: null, error });
      });
    return () => {
      live = false;
    };
  }, [satellite]);

  const current = satellite && folders?.of === satellite ? folders : null;
  return {
    satellites,
    folders: current?.paths ?? null,
    foldersError: current?.error ?? null,
  };
}
