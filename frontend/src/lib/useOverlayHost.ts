import { useMemo } from "react";
import { overlayHost } from "./overlayHost";
import type { OverlayHost } from "./plugins";
import { parseAppRoute } from "./routes";
import { useRoute } from "./useRoute";

/** An `OverlayHost` for the view this component is in, stable while its section stays. */
export function useOverlayHost(): OverlayHost {
  const activeSection = parseAppRoute(useRoute()).mode;
  return useMemo(() => overlayHost(activeSection), [activeSection]);
}
