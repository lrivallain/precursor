import { FolderOpen, Pause, Play, Plus, Satellite, Trash2, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { errorMessage } from "../lib/pywebviewBridge";
import { areaApi } from "./areaApi";
import { addRoot, LIMITS, limitProblem, removeRoot, updateRoot, type LimitKey, type Policy } from "./policyForm";
import { useSatelliteArea, type SatelliteArea } from "./useSatelliteArea";

// Shown inside the gateway UI's Settings (a frame): no page header, no link
// back to the gateway it already sits in.
const EMBEDDED = window.self !== window.top;

const BUTTON =
  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50";

/** This satellite's own settings: what it shares with its gateway, and its link. */
export function SatelliteApp() {
  const area = useSatelliteArea();
  if (area.loadError) return <Shell><p className="text-sm text-red-500">{area.loadError}</p></Shell>;
  if (!area.state || !area.draft) return <Shell><p className="text-sm text-muted">Loading…</p></Shell>;
  return (
    <Shell>
      <LinkCard area={area} />
      {/* Frozen while a save is on its way: its answer replaces the draft. */}
      <fieldset disabled={area.busy} className="space-y-6">
        <SharedFolders area={area} policy={area.draft} />
        <Limits area={area} policy={area.draft} />
      </fieldset>
      <SaveBar area={area} />
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  if (EMBEDDED) return <main className="space-y-6 p-4">{children}</main>;
  return (
    <main className="mx-auto max-w-2xl space-y-6 p-6">
      <header className="flex items-center gap-2">
        <Satellite size={20} className="text-muted" />
        <h1 className="flex-1 text-lg font-semibold">This satellite</h1>
      </header>
      {children}
    </main>
  );
}

function LinkCard({ area }: { area: SatelliteArea }) {
  const s = area.state!;
  const status = s.paused ? "Sharing paused" : s.connected ? "Connected" : "Not connected";
  return (
    <section className="rounded-lg border border-border p-4 space-y-2">
      <div className="flex items-center gap-2">
        <span
          aria-hidden
          className={`h-2 w-2 rounded-full ${s.connected && !s.paused ? "bg-green-500" : "bg-border"}`}
        />
        <span className="font-mono text-sm">{s.name}</span>
        <span className="text-sm text-muted">{status}</span>
      </div>
      <p className="text-xs text-muted break-all">
        Lends its tools to <span className="font-mono">{s.gateway}</span>.{" "}
        {/* A window of its own: this page must stay the area's (and in
            Precursor Manager, its folder picker only answers the area). */}
        {!EMBEDDED && (
          <a className="underline" href={s.gateway_ui} target="_blank" rel="noopener noreferrer">
            Open the gateway
          </a>
        )}
      </p>
      <div className="flex justify-end">
        {s.paused ? (
          <button type="button" className={BUTTON} disabled={area.busy} onClick={area.resume}>
            <Play size={13} /> Resume sharing
          </button>
        ) : (
          <button type="button" className={BUTTON} disabled={area.busy} onClick={area.pause}>
            <Pause size={13} /> Pause sharing
          </button>
        )}
      </div>
      {s.paused && (
        <p className="text-xs text-muted">
          While paused, the gateway sees this satellite as offline. Its UI still opens here.
        </p>
      )}
    </section>
  );
}

function SharedFolders({ area, policy }: { area: SatelliteArea; policy: Policy }) {
  const set = area.setDraft;
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold">Shared folders</h2>
      {area.state!.policy_error && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {area.state!.policy_error} Fix it below and save.
        </p>
      )}
      {policy.roots.length === 0 && (
        <p className="text-xs text-muted">Nothing is shared yet: the gateway can't reach any folder here.</p>
      )}
      <ul className="divide-y divide-border rounded-lg border border-border">
        {policy.roots.map((root, i) => (
          <li key={`${i}:${root.path}`} className="space-y-1 p-3">
            <div className="flex items-center gap-2">
              <span className="flex-1 min-w-0 break-all font-mono text-xs">{root.path}</span>
              <button
                type="button"
                aria-label={`Stop sharing ${root.path}`}
                data-tooltip="Stop sharing"
                className="rounded p-1 text-muted hover:bg-surface hover:text-text"
                onClick={() => set(removeRoot(policy, i))}
              >
                <Trash2 size={13} />
              </button>
            </div>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={root.write} onChange={(e) => set(updateRoot(policy, i, { write: e.target.checked }))} />
              Writing: the gateway may create and replace files here
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={root.commands} onChange={(e) => set(updateRoot(policy, i, { commands: e.target.checked }))} />
              Commands: the gateway may run shell commands from here
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={root.agents} onChange={(e) => set(updateRoot(policy, i, { agents: e.target.checked }))} />
              Agents: the gateway may run an agent (Copilot CLI) in this folder
            </label>
            {(root.commands || root.agents) && (
              <p className="flex items-start gap-1 text-xs text-amber-700 dark:text-amber-400">
                <TriangleAlert size={12} className="mt-0.5 shrink-0" />
                A command or an agent starts in this folder but can reach anything your account can.
              </p>
            )}
          </li>
        ))}
      </ul>
      <AddFolder area={area} policy={policy} />
    </section>
  );
}

function AddFolder({ area, policy }: { area: SatelliteArea; policy: Policy }) {
  const [path, setPath] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    if (!path.trim()) return setProblem(null);
    const timer = setTimeout(() => {
      areaApi.checkPath(path.trim()).then((r) => setProblem(r.problem), (e: unknown) => setProblem(errorMessage(e)));
    }, 250);
    return () => clearTimeout(timer);
  }, [path]);
  const add = (chosen: string) => {
    area.setDraft(addRoot(policy, chosen));
    setPath("");
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <input
        aria-label="Folder to share"
        placeholder="/Users/me/projects"
        className="min-w-0 flex-1 rounded border border-border bg-bg px-2 py-1 font-mono text-xs"
        value={path}
        onChange={(e) => setPath(e.target.value)}
      />
      {area.native && (
        <button
          type="button"
          className={BUTTON}
          onClick={() => void area.native!.pick_folder().then((chosen) => chosen && add(chosen))}
        >
          <FolderOpen size={13} /> Choose…
        </button>
      )}
      <button type="button" className={BUTTON} disabled={!path.trim() || problem !== null} onClick={() => add(path)}>
        <Plus size={13} /> Share
      </button>
      {problem && <p className="w-full text-xs text-amber-700 dark:text-amber-400">{problem}</p>}
    </div>
  );
}

function Limits({ area, policy }: { area: SatelliteArea; policy: Policy }) {
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold">Limits</h2>
      {(Object.keys(LIMITS) as LimitKey[]).map((key) => {
        const problem = limitProblem(key, policy[key]);
        return (
          <label key={key} className="grid grid-cols-[1fr_10rem] items-center gap-2 text-xs">
            <span>{LIMITS[key].label}</span>
            <input
              type="number"
              className="rounded border border-border bg-bg px-2 py-1"
              value={policy[key]}
              onChange={(e) => area.setDraft({ ...policy, [key]: Number(e.target.value) })}
            />
            {problem && <span className="col-span-2 text-amber-700 dark:text-amber-400">{problem}</span>}
          </label>
        );
      })}
    </section>
  );
}

function SaveBar({ area }: { area: SatelliteArea }) {
  // Asked on the page: in a frame (Settings), browsers block window.confirm.
  const [confirming, setConfirming] = useState(false);
  const invalid = (Object.keys(LIMITS) as LimitKey[]).some((k) => limitProblem(k, area.draft![k]));
  const save = () => {
    if (area.wouldRemoveAll && !confirming) return setConfirming(true);
    setConfirming(false);
    area.save();
  };
  return (
    <footer className="space-y-2 border-t border-border pt-4">
      {confirming && (
        <p role="alert" className="flex items-center gap-2 text-xs text-amber-700 dark:text-amber-400">
          <TriangleAlert size={12} className="shrink-0" />
          This stops sharing every folder with the gateway. Save again to confirm.
          <button type="button" className="underline" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </p>
      )}
      <div className="flex items-center justify-end gap-3">
        {area.error && <p className="flex-1 text-xs text-red-500">{area.error}</p>}
        <span className="text-xs text-muted break-all">{area.state!.policy_file}</span>
        <button type="button" className="text-xs underline" disabled={!area.changed || area.busy} onClick={area.discard}>
          Discard
        </button>
        <button type="button" className={BUTTON} disabled={!area.savable || invalid || area.busy} onClick={save}>
          {confirming ? "Stop sharing everything" : "Save"}
        </button>
      </div>
    </footer>
  );
}
