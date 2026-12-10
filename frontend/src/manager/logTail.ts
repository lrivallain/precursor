// Re-reads an instance's log every `everyMs`, one read at a time.
import type { LogTail, ManagerBridge } from "./bridge";

const LINES = 200;

/** Starts reading `name`'s log (now, then every `everyMs`); returns the stop. */
export function pollLogTail(
  bridge: Pick<ManagerBridge, "log_tail">,
  name: string,
  everyMs: number,
  onTail: (tail: LogTail) => void,
): () => void {
  let stopped = false;
  let reading = false;
  const read = async () => {
    if (reading) return;
    reading = true;
    try {
      const next = await bridge.log_tail(name, LINES);
      if (!stopped) onTail(next);
    } catch {
      // A log that can't be read shows as empty; the next poll tries again.
    } finally {
      reading = false;
    }
  };
  void read();
  const timer = setInterval(() => void read(), everyMs);
  return () => {
    stopped = true;
    clearInterval(timer);
  };
}
