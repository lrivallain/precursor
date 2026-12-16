import { useMemo } from "react";
import { resolveOverlays, type SectionPlugin } from "../../lib/plugins";
import { useOverlayHost } from "../../lib/useOverlayHost";
import { PluginBoundary } from "../PluginBoundary";

/**
 * Plugins' app-wide overlays (`registerOverlay`), mounted once by `AppShell`
 * inside the active tab's route source. Each sits in a `PluginBoundary`: it is
 * on every page, so a throw would otherwise blank the app.
 */
export function PluginOverlays({ sections }: { sections: SectionPlugin[] }) {
  const list = useMemo(() => resolveOverlays(sections.map((s) => s.id)), [sections]);
  const host = useOverlayHost();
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
