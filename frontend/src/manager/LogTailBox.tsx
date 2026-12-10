import { useLayoutEffect, useRef } from "react";
import type { ManagerBridge } from "./bridge";
import { useLogTail } from "./useLogTail";

// Within this many pixels of the bottom, new lines keep the view at the end.
const STICK_PX = 24;

/**
 * The instance's log, live; stays scrolled to the end unless scrolled up.
 * `paused` while a call runs on the instance (a rename moves its log file).
 */
export function LogTailBox({ bridge, name, paused }: { bridge: ManagerBridge; name: string; paused: boolean }) {
  const { path, lines } = useLogTail(bridge, name, paused);
  const box = useRef<HTMLPreElement>(null);
  const atEnd = useRef(true);
  const text = lines.join("\n");

  useLayoutEffect(() => {
    atEnd.current = true;
  }, [name]);
  useLayoutEffect(() => {
    const el = box.current;
    if (el && atEnd.current) el.scrollTop = el.scrollHeight;
  }, [text]);

  return (
    <div className="flex min-h-0 flex-col gap-1">
      <div className="flex items-baseline gap-2 text-xs text-muted">
        <span>Log (live)</span>
        {path && <span className="truncate font-mono" data-tooltip={path}>{path}</span>}
      </div>
      <pre
        ref={box}
        onScroll={(e) => {
          const el = e.currentTarget;
          atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_PX;
        }}
        className="m-0 h-40 min-h-24 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-[#0b0d10] px-3 py-2.5 font-mono text-xs leading-normal text-gray-300"
        aria-label={`Log of ${name}`}
        tabIndex={0}
      >
        {text || (path ? "— empty —" : "— no log yet —")}
      </pre>
    </div>
  );
}
