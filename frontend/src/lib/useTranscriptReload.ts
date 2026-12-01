import { useEffect, useRef } from "react";
import { convKey } from "./streamStore";
import { useTabId } from "./tabContext";
import { onTranscriptChanged } from "./transcriptSync";

/**
 * Reload this workspace's copy of a conversation when another copy in this
 * window changed its transcript (lib/transcriptSync.ts). `current` reads the
 * id shown now; `reload` remounts the panel.
 */
export function useTranscriptReload(kind: "topic" | "chat", current: () => number | null, reload: () => void): void {
  const tabId = useTabId();
  const latest = useRef({ current, reload });
  latest.current = { current, reload };
  useEffect(
    () =>
      onTranscriptChanged((key, origin) => {
        const id = latest.current.current();
        if (origin !== tabId && id != null && key === convKey(kind, id)) latest.current.reload();
      }),
    [kind, tabId],
  );
}
