// The Manager's state: the last snapshot (polled), the selected instance, the
// instances with a call in flight, and the last error or notice.
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage, type InstanceRow, type ManagerBridge, type Snapshot } from "./bridge";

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
  error: string;
  clearError: () => void;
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

export function useManager(bridge: ManagerBridge): Manager {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [selectedName, select] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useNotice();
  const { busy, add, remove } = useBusySet();
  // A poll landing mid-call could show the state from before it.
  const inFlight = useRef(0);

  const refresh = useCallback(async () => {
    if (inFlight.current > 0) return;
    inFlight.current++;
    try {
      setSnapshot(await bridge.snapshot());
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      inFlight.current--;
    }
  }, [bridge]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  const call = useCallback(
    async (name: string, action: Action, selectAfter?: string) => {
      inFlight.current++;
      add(name);
      try {
        const next = await action(bridge);
        if (next) setSnapshot(next);
        if (selectAfter) select(selectAfter);
      } catch (e) {
        throw new Error(errorMessage(e));
      } finally {
        inFlight.current--;
        remove(name);
      }
    },
    [bridge, add, remove],
  );

  const run = useCallback(
    async (name: string, action: Action, done?: string) => {
      try {
        await call(name, action);
        setError("");
        if (done) setNotice(done);
        return true;
      } catch (e) {
        setError(errorMessage(e));
        return false;
      }
    },
    [call, setNotice],
  );

  const rows = snapshot?.instances ?? [];
  const selected = rows.find((r) => r.name === selectedName) ?? rows[0] ?? null;
  const isBusy = useCallback((name: string) => busy.has(name) || busy.has(ALL), [busy]);
  const clearError = useCallback(() => setError(""), []);

  return { bridge, snapshot, selected, select, isBusy, error, clearError, notice, notify: setNotice, call, run };
}
