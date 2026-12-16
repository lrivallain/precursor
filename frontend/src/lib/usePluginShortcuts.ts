import { useEffect, useRef } from "react";
import { isModalOpen } from "./openModal";
import { overlayHost } from "./overlayHost";
import { pluginShortcutFor, pluginShortcuts, runPluginShortcut } from "./pluginShortcuts";
import type { SectionPlugin } from "./plugins";
import { parseAppRoute } from "./routes";
import { getTabsStore } from "./tabsStore";
import { isControlTarget, isTypingTarget } from "./typingTarget";
import { workspaceRegistry } from "./workspaceRegistry";

/**
 * The window's one listener for plugins' shortcuts (`registerShortcut`),
 * called once by `AppShell` after core's. It listens in the bubble phase, so a
 * key a component or a core handler already took (`defaultPrevented`, or
 * stopped) never reaches a plugin, and the `t` sequence's keys neither. A
 * shortcut runs for the focused tab only (its host acts on the active
 * workspace), never while a dialog is open.
 */
export function usePluginShortcuts(enabledSections: SectionPlugin[]): void {
  const sectionsRef = useRef(enabledSections);
  sectionsRef.current = enabledSections;
  useEffect(() => {
    function onKey(e: KeyboardEvent): void {
      // Picked first, so a collision with a key core already took is still warned about.
      const shortcut = pluginShortcutFor(e, pluginShortcuts(), {
        typing: isTypingTarget(e),
        onControl: isControlTarget(e),
        sections: { enabled: sectionsRef.current },
      });
      if (!shortcut || e.defaultPrevented || isModalOpen() || !workspaceRegistry.active()) return;
      e.preventDefault();
      // A held key repeats: the shortcut ran on the first press.
      if (e.repeat) return;
      const section = parseAppRoute(getTabsStore().activeSource.location()).mode;
      runPluginShortcut(shortcut, overlayHost(section), e);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
