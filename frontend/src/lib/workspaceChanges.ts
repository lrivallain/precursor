import { useEffect, useRef } from "react";
import { Emitter } from "./externalStore";

/**
 * Fired when a workspace changed where the list can't see it (its folder, #709),
 * so every view holding the workspaces reloads them.
 */
export const workspaceChanges = new Emitter();

/**
 * On each change, reload a list that was loaded; one never loaded is read
 * fresh when its view first needs it. Returns the unsubscribe.
 */
export function followWorkspaceChanges(isLoaded: () => boolean, reload: () => void): () => void {
  return workspaceChanges.subscribe(() => {
    if (isLoaded()) reload();
  });
}

/**
 * `followWorkspaceChanges` for a component's lifetime, reading its latest
 * state. Call it where the list lives (the controller), not in a view that
 * unmounts while the list stays.
 */
export function useWorkspaceChanges(isLoaded: () => boolean, reload: () => void): void {
  const latest = useRef({ isLoaded, reload });
  useEffect(() => {
    latest.current = { isLoaded, reload };
  });
  useEffect(
    () =>
      followWorkspaceChanges(
        () => latest.current.isLoaded(),
        () => latest.current.reload(),
      ),
    [],
  );
}
