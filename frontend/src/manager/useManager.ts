// The Manager's state: the last snapshot (polled), the selected instance, the
// instances with a call in flight, and the last error (an action's, else the
// poll's) or notice.
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { errorMessage, type InstanceRow, type ManagerBridge, type Snapshot } from "./bridge";
import { Generations, PollFailures } from "./pollGuard";

const POLL_MS = 3_000;
const NOTICE_MS = 2_500;
/** The busy key of a call on every instance (Start all, Stop all). */
export const ALL = "*";

type Action = (bridge: ManagerBridge) => Promise<Snapshot | null>;

export interface Manager {
  bridge: ManagerBridge;
  snapshot: Snapshot | null;
  selected: InstanceRow | null;
  select: (name: string) => void;
  isBusy: (name: string) => boolean;
  /** Some call is in flight, on any instance. */
  anyBusy: boolean;
  /** The failed action's message, else the failing poll's; "" when none. */
  error: string;
  clearError: () => void;
  /** Shows `text` in the error banner (a failure no form is left to show). */
  showError: (text: string) => void;
  notice: string;
  /** Shows `text` briefly at the bottom of the window. */
  notify: (text: string) => void;
  /**
   * Runs `action` for `name`, then selects `selectAfter` if given (with the
   * new snapshot, so the selection never jumps in between). Throws its
   * message, for forms that show it inline.
   */
  call: (name: string, action: Action, selectAfter?: string) => Promise<void>;
  /** Like `call`, but shows a failure in the error banner; true on success. */
  run: (name: string, action: Action, done?: string) => Promise<boolean>;
}

function useBusySet() {
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const add = useCallback((key: string) => setBusy((prev) => new Set(prev).add(key)), []);
  const remove = useCallback(
    (key: string) =>
      setBusy((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      }),
    [],
  );
  return { busy, add, remove };
}

function useNotice(): [string, (text: string) => void] {
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [notice]);
  return [notice, setNotice];
}

/** The polled snapshot; its failures are reported once, not on every tick. */
function usePolledSnapshot(bridge: ManagerBridge, actions: RefObject<number>) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [pollError, setPollError] = useState("");
  const generations = useRef(new Generations());
  const failures = useRef(new PollFailures());
  const polling = useRef(false);

  const refresh = useCallback(async () => {
    // A poll landing mid-call could show the state from before it.
    if (polling.current || actions.current > 0) return;
    polling.current = true;
    const ticket = generations.current.ticket();
    try {
      const next = await bridge.snapshot();
      if (generations.current.isStale(ticket)) return;
      setSnapshot(next);
      failures.current.succeeded();
      setPollError("");
    } catch (e) {
      const message = errorMessage(e);
      if (failures.current.failed(message)) setPollError(message);
    } finally {
      polling.current = false;
    }
  }, [bridge, actions]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  return { snapshot, setSnapshot, generations: generations.current, pollError, setPollError };
}

export function useManager(bridge: ManagerBridge): Manager {
  const actions = useRef(0);
  const { snapshot, setSnapshot, generations, pollError, setPollError } = usePolledSnapshot(bridge, actions);
  const [selectedName, select] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useNotice();
  const { busy, add, remove } = useBusySet();

  const call = useCallback(
    async (name: string, action: Action, selectAfter?: string) => {
      actions.current++;
      generations.actionStarted();
      add(name);
      try {
        const next = await action(bridge);
        if (next) {
          generations.actionApplied();
          setSnapshot(next);
        }
        if (selectAfter) select(selectAfter);
      } catch (e) {
        throw new Error(errorMessage(e));
      } finally {
        actions.current--;
        remove(name);
      }
    },
    [bridge, add, remove, generations, setSnapshot],
  );

  const run = useCallback(
    async (name: string, action: Action, done?: string) => {
      setActionError("");
      try {
        await call(name, action);
        if (done) setNotice(done);
        return true;
      } catch (e) {
        setActionError(errorMessage(e));
        return false;
      }
    },
    [call, setNotice],
  );

  const rows = snapshot?.instances ?? [];
  const selected = rows.find((r) => r.name === selectedName) ?? rows[0] ?? null;
  const isBusy = useCallback((name: string) => busy.has(name) || busy.has(ALL), [busy]);
  // A dismissed poll failure stays hidden until it changes (PollFailures).
  const clearError = useCallback(() => {
    setActionError("");
    setPollError("");
  }, [setPollError]);

  return {
    bridge,
    snapshot,
    selected,
    select,
    isBusy,
    anyBusy: busy.size > 0,
    error: actionError || pollError,
    clearError,
    showError: setActionError,
    notice,
    notify: setNotice,
    call,
    run,
  };
}
