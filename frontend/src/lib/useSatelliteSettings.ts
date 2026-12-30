// State and actions of a satellite's settings, for its own page and for the
// gateway UI's native tab: the link, the policy draft, saving, and a change
// waiting for approval on the satellite's own page.
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "./pywebviewBridge";
import { useBusyAction } from "./useBusyAction";
import { removesEverything, samePolicy, toPolicy, type Policy } from "./satellitePolicy";
import type { ChangeResult, Proposal, ProposalStatus, SatelliteClient, SatelliteState } from "./satelliteSettings";

const POLL_MS = 5_000;
const STATUS_POLL_MS = 1_500;

/** The policy the draft started from, and the file version it was read at: always together. */
interface Baseline {
  policy: Policy;
  version: string;
}

export interface Waiting extends Proposal {
  /** The last word on it: pending until the satellite's page answers. */
  status: ProposalStatus;
  /** Whether its approval changes the file (a policy), so the draft follows it; a resume doesn't. */
  adopts: boolean;
}

export function useSatelliteSettings(client: SatelliteClient) {
  const [state, setState] = useState<SatelliteState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [draft, setDraft] = useState<Policy | null>(null);
  const [waiting, setWaiting] = useState<Waiting | null>(null);
  const { busy, error, run } = useBusyAction();
  // The poll adopts a change made elsewhere (by hand, another window) unless
  // the user is editing: then the baseline stays, and the save is refused.
  const editing = useRef(false);

  const adopt = useCallback((next: SatelliteState) => {
    setLoadError(null);
    setState(next);
    const policy = toPolicy(next.policy);
    setBaseline({ policy, version: next.policy_version });
    setDraft(policy);
  }, []);

  useEffect(() => {
    client.state().then(adopt, (e: unknown) => setLoadError(errorMessage(e)));
    const timer = setInterval(() => {
      client.state().then((s) => (editing.current ? setState(s) : adopt(s)), () => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [adopt, client]);

  // A proposal: follow it until the satellite's page answers, then reload.
  const waitingId = waiting?.status === "pending" ? waiting.proposal : null;
  const waitingAdopts = !!waiting?.adopts;
  useEffect(() => {
    if (!waitingId || !client.status) return;
    const timer = setInterval(() => {
      client.status!(waitingId).then(
        ({ status }) => {
          if (status === "pending") return;
          setWaiting((w) => (w && w.proposal === waitingId ? { ...w, status } : w));
          // Approved policy: the file is the draft now. Otherwise (refused, or
          // a resume, which leaves the file alone) keep the draft as it is.
          client.state().then(status === "approved" && waitingAdopts ? adopt : setState, () => {});
        },
        () => {},
      );
    }, STATUS_POLL_MS);
    return () => clearInterval(timer);
  }, [adopt, client, waitingId, waitingAdopts]);

  const changed = !!baseline && !!draft && !samePolicy(baseline.policy, draft);
  // A broken file is saved as the draft shows it, even unchanged: that repairs it.
  const savable = changed || (!!state?.policy_error && !!draft);
  useEffect(() => {
    editing.current = changed || busy || waitingId !== null;
  }, [changed, busy, waitingId]);

  const settle = (result: ChangeResult, adoptState: boolean) => {
    if (result.proposal) {
      setWaiting({ ...result.proposal, status: "pending", adopts: adoptState });
      if (result.proposal.confirm_url) {
        window.open(result.proposal.confirm_url, "_blank", "popup,noopener,width=560,height=640");
      }
      setState(result.state);
      return;
    }
    if (adoptState) adopt(result.state);
    else setState(result.state);
  };

  return {
    state,
    loadError,
    draft,
    setDraft,
    changed,
    savable,
    busy,
    error,
    waiting,
    dismissWaiting: () => setWaiting(null),
    wouldRemoveAll: !!baseline && !!draft && removesEverything(baseline.policy, draft),
    checkPath: client.checkPath,
    save: () =>
      draft && baseline && void run(async () => settle(await client.savePolicy(draft, baseline.version), true)),
    discard: () => baseline && setDraft(baseline.policy),
    // The link's state only: the baseline stays as it was read.
    pause: () => void run(async () => settle(await client.pause(), false)),
    resume: () => void run(async () => settle(await client.resume(), false)),
  };
}

export type SatelliteSettingsView = ReturnType<typeof useSatelliteSettings>;
