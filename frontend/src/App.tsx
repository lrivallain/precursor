import { AppShell } from "./components/shell/AppShell";
import { TabHost } from "./components/tabs/TabHost";

// The app-wide shell around the window's tabs, each a workspace on its own route.
export default function App() {
  return (
    <AppShell>
      <TabHost />
    </AppShell>
  );
}
