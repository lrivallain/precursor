import { Check } from "lucide-react";
import { useState, type ReactNode } from "react";
import { InstanceLogo } from "../manager/InstanceLogo";
import { StateDot } from "../manager/StateBadge";
import type { QuickInstance, QuickTopic } from "./bridge";
import { composing, digitHint } from "./quickState";

const PANEL = "mt-1.5 rounded-xl border border-border bg-surface p-1 text-sm";
const ROW = "grid w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-border/50";

function Tick({ on }: { on: boolean }) {
  return <span className="flex justify-center">{on && <Check size={14} className="text-accent" />}</span>;
}

/** Every instance with its tinted logo, its ⌘1-9 and its state. */
export function InstanceMenu({
  instances,
  current,
  mac,
  onChoose,
}: {
  instances: QuickInstance[];
  current: string | null;
  mac: boolean;
  onChoose: (name: string) => void;
}) {
  const stopped = instances.find((i) => i.name === current && i.state === "stopped");
  return (
    <div role="listbox" aria-label="Instances" className={PANEL}>
      {instances.map((row, index) => (
        <button
          key={row.name}
          type="button"
          role="option"
          aria-selected={row.name === current}
          onClick={() => onChoose(row.name)}
          className={`${ROW} grid-cols-[16px_20px_1fr_auto_auto] ${row.name === current ? "bg-border/40" : ""}`}
        >
          <Tick on={row.name === current} />
          <span className={row.state === "running" ? "" : "opacity-50"}>
            <InstanceLogo row={row} size={20} />
          </span>
          <span className="truncate">{row.label}</span>
          <span className="text-[11px] text-muted">{digitHint(index, mac)}</span>
          <StateDot state={row.state} />
        </button>
      ))}
      {stopped && (
        <p className="mt-1 border-t border-border px-2 pb-0.5 pt-1.5 text-[11px] text-muted">
          {stopped.label} is stopped: it starts when you send.
        </p>
      )}
    </div>
  );
}

/** The topic an agent joins, filtered as typed; "No topic" first. */
export function TopicMenu({
  topics,
  current,
  onChoose,
  onClose,
}: {
  topics: QuickTopic[];
  current: number | null;
  onChoose: (id: number | null) => void;
  onClose: () => void;
}) {
  const [filter, setFilter] = useState("");
  const shown = topics.filter((t) => t.title.toLowerCase().includes(filter.trim().toLowerCase()));
  const row = (id: number | null, label: ReactNode) => (
    <button
      key={id ?? "none"}
      type="button"
      role="option"
      aria-selected={id === current}
      onClick={() => onChoose(id)}
      className={`${ROW} grid-cols-[16px_1fr] ${id === current ? "bg-border/40" : ""}`}
    >
      <Tick on={id === current} />
      <span className="truncate">{label}</span>
    </button>
  );
  return (
    <div className={PANEL}>
      <input
        autoFocus
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        onKeyDown={(e) => {
          if (composing(e.nativeEvent)) return;
          if (e.key === "Enter") {
            e.preventDefault();
            onChoose(shown[0]?.id ?? null);
          } else if (e.key === "Escape") {
            e.preventDefault();
            onClose();
          }
        }}
        placeholder="Filter topics"
        aria-label="Filter topics"
        className="mb-1 w-full border-b border-border bg-transparent px-2 pb-1.5 pt-1 outline-none placeholder:text-muted"
      />
      <div role="listbox" aria-label="Topics" className="max-h-56 overflow-y-auto">
        {!filter && row(null, <span className="text-muted">No topic</span>)}
        {shown.map((t) => row(t.id, t.title))}
        {filter && shown.length === 0 && <p className="px-2 py-1.5 text-xs text-muted">No topic matches.</p>}
      </div>
    </div>
  );
}
