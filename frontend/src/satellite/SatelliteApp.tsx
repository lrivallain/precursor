import { Satellite } from "lucide-react";
import { useEffect, useState } from "react";
import { SatelliteEditor } from "../components/satellite/SatelliteEditor";
import { watchPywebview } from "../lib/pywebviewBridge";
import { useSatelliteSettings } from "../lib/useSatelliteSettings";
import { areaApi, type NativeBridge } from "./areaApi";
import { ConfirmView } from "./ConfirmView";

/** This satellite's own page: its settings, or a change the gateway's UI asks to approve. */
export function SatelliteApp() {
  const proposal = new URLSearchParams(window.location.search).get("p");
  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <header className="flex items-center gap-2">
        <Satellite size={20} className="text-muted" />
        <h1 className="flex-1 text-lg font-semibold">This satellite</h1>
      </header>
      {window.location.pathname.endsWith("/confirm") && proposal ? <ConfirmView id={proposal} /> : <Settings />}
    </main>
  );
}

function Settings() {
  const view = useSatelliteSettings(areaApi);
  const [native, setNative] = useState<NativeBridge | null>(null);
  useEffect(() => watchPywebview<NativeBridge>("pick_folder", setNative, 3_000, window as never), []);
  return <SatelliteEditor view={view} gatewayLink pickFolder={native ? () => native.pick_folder() : undefined} />;
}
