// The last lines of an instance's log, re-read every 2 s while it is shown and
// not `paused` (a rename moves the file: on Windows a read would hold it open).
import { useEffect, useState } from "react";
import type { LogTail, ManagerBridge } from "./bridge";
import { pollLogTail } from "./logTail";

const POLL_MS = 2_000;
const EMPTY: LogTail = { path: null, lines: [] };

export function useLogTail(bridge: ManagerBridge, name: string | null, paused = false): LogTail {
  const [tail, setTail] = useState<{ name: string | null; tail: LogTail }>({ name, tail: EMPTY });

  useEffect(() => {
    if (!name || paused) return;
    return pollLogTail(bridge, name, POLL_MS, (next) => setTail({ name, tail: next }));
  }, [bridge, name, paused]);

  // Another instance's lines never show under this one's name while it loads.
  return tail.name === name ? tail.tail : EMPTY;
}
