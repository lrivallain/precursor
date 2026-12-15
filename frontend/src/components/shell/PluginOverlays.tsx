import { useMemo } from "react";
import { resolveOverlays, type OverlayHost, type SectionPlugin } from "../../lib/plugins";
import { parseAppRoute } from "../../lib/routes";
import { useRoute } from "../../lib/useRoute";
import { workspaceRegistry } from "../../lib/workspaceRegistry";
import { PluginBoundary } from "../PluginBoundary";

/**
 * Plugins' app-wide overlays (`registerOverlay`), mounted once by `AppShell`
 * inside the active tab's route source. Each sits in a `PluginBoundary`: it is
 * on every page, so a throw would otherwise blank the app.
 */
export function PluginOverlays({ sections }: { sections: SectionPlugin[] }) {
  const route = useRoute();
  const activeSection = parseAppRoute(route).mode;
  const list = useMemo(() => resolveOverlays(sections.map((s) => s.id)), [sections]);
  const host = useMemo<OverlayHost>(
    () => ({
      activeSection,
      openSection: (id) => workspaceRegistry.dispatch((ws) => void ws.changeMode(id)),
    }),
    [activeSection],
  );
  if (list.length === 0) return null;
  return (
    <>
      {list.map(({ id, Component: Overlay }) => (
        <PluginBoundary key={id} what={`plugin overlay "${id}"`}>
          <Overlay host={host} />
        </PluginBoundary>
      ))}
    </>
  );
}
