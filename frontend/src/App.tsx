import { AppShell } from "./components/shell/AppShell";
import { TabWorkspace } from "./components/shell/TabWorkspace";
import { RouteSourceProvider } from "./lib/useRoute";
import { browserRouteSource } from "./lib/routeSource";

// The app-wide shell around its workspaces. Today there is one workspace, on
// the browser's own history.
export default function App() {
  return (
    <AppShell>
      <RouteSourceProvider source={browserRouteSource}>
        <TabWorkspace />
      </RouteSourceProvider>
    </AppShell>
  );
}
