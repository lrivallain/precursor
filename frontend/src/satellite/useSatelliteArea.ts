// State and actions of the satellite's area: its link, its policy draft, saving.
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage, watchPywebview } from "../lib/pywebviewBridge";
import { useBusyAction } from "../lib/useBusyAction";
import { areaApi, type AreaState, type NativeBridge } from "./areaApi";
import { SATELLITE_DIRTY } from "../lib/satelliteProbe";
import { removesEverything, samePolicy, toPolicy, type Policy } from "./policyForm";

const POLL_MS = 5_000;

/** The policy the draft started from, and the file version it was read at: always together. */
interface Baseline {
  policy: Policy;
  version: string;
}

export function useSatelliteArea() {
  const [state, setState] = useState<AreaState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [draft, setDraft] = useState<Policy | null>(null);
  const [native, setNative] = useState<NativeBridge | null>(null);
  const { busy, error, run } = useBusyAction();
  // The poll adopts a change made elsewhere (by hand, another window) unless
  // the user is editing: then the baseline stays, and the save is refused.
  const editing = useRef(false);

  const adopt = useCallback((next: AreaState) => {
    setLoadError(null);
    setState(next);
    const policy = toPolicy(next.policy);
    setBaseline({ policy, version: next.policy_version });
    setDraft(policy);
  }, []);

  useEffect(() => {
    areaApi.state().then(adopt, (e: unknown) => setLoadError(errorMessage(e)));
    const timer = setInterval(() => {
      areaApi.state().then((s) => (editing.current ? setState(s) : adopt(s)), () => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [adopt]);

  useEffect(
    () => watchPywebview<NativeBridge>("pick_folder", setNative, 3_000, window as never),
    [],
  );

  const changed = !!baseline && !!draft && !samePolicy(baseline.policy, draft);
  // A broken file is saved as the draft shows it, even unchanged: that repairs it.
  const savable = changed || (!!state?.policy_error && !!draft);
  useEffect(() => {
    editing.current = changed || busy;
  }, [changed, busy]);
  const gatewayUi = state?.gateway_ui;
  useEffect(() => {
    // In Settings (a frame), its close guard asks before losing these edits.
    // Only a boolean, and only to the gateway UI's origin.
    if (window.parent === window || !gatewayUi) return;
    window.parent.postMessage({ type: SATELLITE_DIRTY, dirty: changed }, new URL(gatewayUi).origin);
  }, [changed, gatewayUi]);
  return {
    state,
    loadError,
    draft,
    setDraft,
    changed,
    savable,
    busy,
    error,
    native,
    wouldRemoveAll: !!baseline && !!draft && removesEverything(baseline.policy, draft),
    save: () =>
      draft &&
      baseline &&
      void run(async () => adopt(await areaApi.savePolicy(draft, baseline.version))),
    discard: () => baseline && setDraft(baseline.policy),
    // The link's state only: the baseline stays as it was read.
    pause: () => void run(async () => setState(await areaApi.pause())),
    resume: () => void run(async () => setState(await areaApi.resume())),
  };
}

export type SatelliteArea = ReturnType<typeof useSatelliteArea>;
