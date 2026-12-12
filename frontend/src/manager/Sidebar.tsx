import type { QuickPromptInfo, UpdateSettingsInfo } from "./bridge";
import type { Manager } from "./useManager";
import { ALL } from "./useManager";
import { InstanceLogo } from "./InstanceLogo";
import { shownState } from "./instanceState";
import { StateDot } from "./StateBadge";
import { BUTTON } from "./ui";
import { channelLabel } from "./useManagerUpdates";

/** Every instance with its state; Add, Start all and Stop all; the update channel and the quick prompt's shortcut. */
export function Sidebar({
  manager,
  quickPrompt,
  updates,
  onAdd,
  onQuickPrompt,
  onUpdates,
}: {
  manager: Manager;
  quickPrompt: QuickPromptInfo | null;
  updates: UpdateSettingsInfo | null;
  onAdd: () => void;
  onQuickPrompt: () => void;
  onUpdates: () => void;
}) {
  const { snapshot, selected, select, isBusy, anyBusy, run } = manager;
  const rows = snapshot?.instances ?? [];
  const anyStopped = rows.some((r) => r.state === "stopped");
  const anyRunning = rows.some((r) => r.state === "running");
  return (
    <aside className="flex min-h-0 flex-col gap-0.5 border-r border-border bg-surface px-2 py-2.5">
      <div className="px-2 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted">Instances</div>
      <nav className="flex min-h-0 flex-col gap-0.5 overflow-auto" aria-label="Instances">
        {rows.map((row) => (
          <button
            key={row.name}
            type="button"
            onClick={() => select(row.name)}
            aria-current={row.name === selected?.name ? "true" : undefined}
            className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm ${
              row.name === selected?.name ? "bg-accent/15" : "hover:bg-bg"
            }`}
          >
            <InstanceLogo row={row} size={18} />
            <span className="min-w-0 flex-1 truncate">{row.name}</span>
            <StateDot state={shownState(row, isBusy(row.name))} />
          </button>
        ))}
      </nav>
      <button type="button" className="mx-2 mt-1.5 rounded-md px-0 py-1 text-left text-sm text-accent hover:underline" onClick={onAdd}>
        ＋ Add instance
      </button>
      <div className="flex-1" />
      <button
        type="button"
        onClick={onUpdates}
        className="mx-1 flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-bg"
        data-tooltip="The update channel and checks, for every instance"
      >
        <span className="flex-1">Updates</span>
        <span className="text-[11px] text-muted">{channelLabel(updates)}</span>
      </button>
      <button
        type="button"
        onClick={onQuickPrompt}
        className="mx-1 mb-2 flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-bg"
        data-tooltip="A bar over any app to start a chat or an agent"
      >
        <span className="flex-1">Quick prompt</span>
        <kbd className="rounded border border-border px-1 font-sans text-[11px] text-muted">
          {quickPrompt?.enabled ? quickPrompt.label : "Off"}
        </kbd>
      </button>
      {/* Not while any call runs: an instance mid-start or mid-rename would race it. */}
      <div className="flex gap-1.5 px-1">
        <button
          type="button"
          className={BUTTON}
          disabled={!anyStopped || anyBusy}
          onClick={() => void run(ALL, (b) => b.start_all(), "Started every instance")}
        >
          Start all
        </button>
        <button
          type="button"
          className={BUTTON}
          disabled={!anyRunning || anyBusy}
          onClick={() => void run(ALL, (b) => b.stop_all(), "Stopped every instance")}
        >
          Stop all
        </button>
      </div>
      {snapshot?.version && <div className="px-2 pt-2 text-[11px] text-muted">Precursor {snapshot.version}</div>}
    </aside>
  );
}
