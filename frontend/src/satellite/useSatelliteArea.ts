// State and actions of the satellite's area: its link, its policy draft, saving.
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage, watchPywebview } from "../lib/pywebviewBridge";
import { useBusyAction } from "../lib/useBusyAction";
import { areaApi, type AreaState, type NativeBridge } from "./areaApi";
import { removesEverything, samePolicy, toPolicy, type Policy } from "./policyForm";

const POLL_MS = 5_000;

export function useSatelliteArea() {
  const [state, setState] = useState<AreaState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saved, setSaved] = useState<Policy | null>(null);
  const [draft, setDraft] = useState<Policy | null>(null);
  const [native, setNative] = useState<NativeBridge | null>(null);
  const { busy, error, run } = useBusyAction();
  // The poll adopts a change made elsewhere (by hand, another window) unless
  // the user is editing: then the save is refused and says to reload.
  const editing = useRef(false);

  const adopt = useCallback((next: AreaState) => {
    setState(next);
    const policy = toPolicy(next.policy);
    setSaved(policy);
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

  const dirty = !!saved && !!draft && !samePolicy(saved, draft);
  editing.current = dirty;
  // Read at the version the draft started from: a change since makes the save fail.
  const [version, setVersion] = useState("");
  useEffect(() => {
    if (state && !dirty) setVersion(state.policy_version);
  }, [state, dirty]);
  return {
    state,
    loadError,
    draft,
    setDraft,
    dirty,
    busy,
    error,
    native,
    wouldRemoveAll: !!saved && !!draft && removesEverything(saved, draft),
    save: () => draft && void run(async () => adopt(await areaApi.savePolicy(draft, version))),
    discard: () => saved && setDraft(saved),
    pause: () => void run(async () => setState(await areaApi.pause())),
    resume: () => void run(async () => setState(await areaApi.resume())),
  };
}

export type SatelliteArea = ReturnType<typeof useSatelliteArea>;
