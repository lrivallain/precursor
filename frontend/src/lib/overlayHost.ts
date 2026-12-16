import type { OverlayHost } from "./plugins";
import { workspaceRegistry } from "./workspaceRegistry";

/**
 * The host a plugin's overlay and its quick action get. `openSection` acts on
 * the active workspace when it is called, so an action that awaits first
 * still lands in the view the user is in.
 */
export function overlayHost(activeSection: string): OverlayHost {
  return {
    activeSection,
    openSection: (id) => workspaceRegistry.dispatch((ws) => void ws.changeMode(id)),
  };
}
