import { useEffect, useRef } from "react";
import { Emitter } from "./externalStore";

/**
 * Fired when a workspace changed where the list can't see it (its folder, #709),
 * so every view showing the workspaces reloads them.
 */
export const workspaceChanges = new Emitter();

/** Run `onChange` (its latest version) on each `workspaceChanges.emit()`. */
export function useWorkspaceChanges(onChange: () => void): void {
  const latest = useRef(onChange);
  useEffect(() => {
    latest.current = onChange;
  });
  useEffect(() => workspaceChanges.subscribe(() => latest.current()), []);
}
