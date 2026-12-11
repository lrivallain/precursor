import { useEffect, useState } from "react";
import { TooltipProvider } from "../components/Tooltip";
import type { QuickBridge, QuickBridgeListener } from "./bridge";
import { QuickBar } from "./QuickBar";
import { useFitWindow, useQuickPrompt } from "./useQuickPrompt";

const KBD = "rounded border border-border px-1 font-sans";

/**
 * The quick prompt window: waits for pywebview's bridge, or says how to open
 * it (until a late bridge comes after all). `connect` subscribes to the bridge.
 */
export function QuickApp({ connect }: { connect: (onBridge: QuickBridgeListener) => () => void }) {
  const [ready, setReady] = useState<QuickBridge | null | undefined>(undefined);
  useEffect(() => connect(setReady), [connect]);
  return (
    <>
      <TooltipProvider />
      {ready === undefined ? null : ready === null ? <OutsideWindow /> : <Quick bridge={ready} />}
    </>
  );
}

function OutsideWindow() {
  return (
    <p className="p-6 text-center text-sm text-muted">
      Open the quick prompt with its shortcut, from the Precursor tray, or run{" "}
      <code className="rounded bg-surface px-1 font-mono">precursor quick</code>.
    </p>
  );
}

function Quick({ bridge }: { bridge: QuickBridge }) {
  const [mac] = useState(() => /Mac/i.test(navigator.platform));
  const q = useQuickPrompt(bridge, mac);
  const root = useFitWindow(bridge);
  const cmd = mac ? "⌘" : "Ctrl+";
  const notice = q.error || q.blocker;
  return (
    <div ref={root} className="p-1.5">
      <QuickBar q={q} mac={mac} />
      {notice && (
        <p role="alert" className="px-2 pt-1.5 text-xs text-red-600 dark:text-red-400">
          {notice}
        </p>
      )}
      <div className="flex flex-wrap gap-x-3 gap-y-1 px-2 pb-0.5 pt-1.5 text-[11px] text-muted">
        <span>
          <kbd className={KBD}>↵</kbd> send and open
        </span>
        <span>
          <kbd className={KBD}>{cmd}↵</kbd> in the background
        </span>
        <span>
          <kbd className={KBD}>⇧↵</kbd> new line
        </span>
        <span>
          <kbd className={KBD}>{cmd}1–9</kbd> instance
        </span>
        <span>
          <kbd className={KBD}>⇥</kbd> chat / agent
        </span>
        <span className="ml-auto">
          <kbd className={KBD}>esc</kbd> close
        </span>
      </div>
    </div>
  );
}
