// The last lines of an instance's log, re-read every 2 s while it is shown.
import { useEffect, useState } from "react";
import type { LogTail, ManagerBridge } from "./bridge";

const POLL_MS = 2_000;
const LINES = 200;
const EMPTY: LogTail = { path: null, lines: [] };

export function useLogTail(bridge: ManagerBridge, name: string | null): LogTail {
  const [tail, setTail] = useState<{ name: string | null; tail: LogTail }>({ name, tail: EMPTY });

  useEffect(() => {
    if (!name) return;
    let cancelled = false;
    let reading = false;
    const read = async () => {
      if (reading) return;
      reading = true;
      try {
        const next = await bridge.log_tail(name, LINES);
        if (!cancelled) setTail({ name, tail: next });
      } catch {
        // A log that can't be read shows as empty; the next poll tries again.
      } finally {
        reading = false;
      }
    };
    void read();
    const timer = setInterval(() => void read(), POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [bridge, name]);

  // Another instance's lines never show under this one's name while it loads.
  return tail.name === name ? tail.tail : EMPTY;
}
