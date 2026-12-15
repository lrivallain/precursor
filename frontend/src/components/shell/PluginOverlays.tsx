import { useMemo } from "react";
import { resolveOverlays, type OverlayHost, type SectionPlugin } from "../../lib/plugins";
import { useRoute } from "../../lib/useRoute";
import { workspaceRegistry } from "../../lib/workspaceRegistry";

/** The first path segment: the section on screen (`/jarvis/…` → `jarvis`). */
export function sectionOf(pathname: string): string {
  return pathname.split("/").filter(Boolean)[0] ?? "";
}

/**
 * Plugins' app-wide overlays (`registerOverlay`), mounted once by `AppShell`
 * inside the active tab's route source.
 */
export function PluginOverlays({ sections }: { sections: SectionPlugin[] }) {
  const route = useRoute();
  const activeSection = sectionOf(route.pathname);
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
      {list.map(({ id, Component }) => (
        <Component key={id} host={host} />
      ))}
    </>
  );
}
