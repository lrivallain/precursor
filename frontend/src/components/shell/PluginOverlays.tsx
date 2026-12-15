import { Component, useMemo, type ReactNode } from "react";
import { resolveOverlays, type OverlayHost, type SectionPlugin } from "../../lib/plugins";
import { parseAppRoute } from "../../lib/routes";
import { useRoute } from "../../lib/useRoute";
import { workspaceRegistry } from "../../lib/workspaceRegistry";

/**
 * Keeps one plugin's overlay from taking the whole window down: AppShell
 * mounts it on every page, so a throw there would otherwise blank the app.
 */
class OverlayBoundary extends Component<{ id: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: unknown): void {
    console.error(`Plugin overlay "${this.props.id}" failed and was hidden:`, error);
  }

  render(): ReactNode {
    return this.state.failed ? null : this.props.children;
  }
}

/**
 * Plugins' app-wide overlays (`registerOverlay`), mounted once by `AppShell`
 * inside the active tab's route source.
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
        <OverlayBoundary key={id} id={id}>
          <Overlay host={host} />
        </OverlayBoundary>
      ))}
    </>
  );
}
