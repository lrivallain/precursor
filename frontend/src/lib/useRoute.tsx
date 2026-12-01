import { createContext, useContext, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { browserRouteSource, locHref, resolveLoc, type Loc, type RouteSource } from "./routeSource";

// Outside any provider the route is the window's history, as it always was.
const RouteSourceContext = createContext<RouteSource>(browserRouteSource);

/** Give a subtree its own route source (the browser history, or a memory source). */
export function RouteSourceProvider({ source, children }: { source: RouteSource; children: ReactNode }) {
  return <RouteSourceContext.Provider value={source}>{children}</RouteSourceContext.Provider>;
}

/** The route source of this view: read `location()` and `navigate()` in handlers and effects. */
export function useRouteSource(): RouteSource {
  return useContext(RouteSourceContext);
}

/** This view's current location; re-renders on every route change. */
export function useRoute(): Loc {
  const source = useRouteSource();
  const href = useSyncExternalStore(source.subscribe, () => locHref(source.location()));
  return useMemo(() => resolveLoc(href), [href]);
}
