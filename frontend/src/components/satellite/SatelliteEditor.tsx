// A satellite's settings, edited the same way on its own page and in the
// gateway UI's native Settings tab (ADR-0003 §16, #726).
import { ExternalLink, FolderOpen, Hourglass, Pause, Play, Plus, Trash2, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { errorMessage } from "../../lib/pywebviewBridge";
import { addRoot, LIMITS, limitProblem, removeRoot, updateRoot, type LimitKey, type Policy } from "../../lib/satellitePolicy";
import type { SatelliteSettingsView } from "../../lib/useSatelliteSettings";

export type PickFolder = () => Promise<string | null>;

const BUTTON =
  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50";

/** The whole editor: the link, a change waiting for approval, folders, limits, Save. */
export function SatelliteEditor({
  view,
  gatewayLink = false,
  pickFolder,
}: {
  view: SatelliteSettingsView;
  gatewayLink?: boolean;
  pickFolder?: PickFolder;
}) {
  if (view.loadError) return <p className="text-sm text-red-500">{view.loadError}</p>;
  if (!view.state || !view.draft) return <p className="text-sm text-muted">Loading…</p>;
  return (
    <div className="space-y-6">
      <LinkCard view={view} gatewayLink={gatewayLink} />
      <WaitingNotice view={view} />
      {/* Frozen while a save is on its way: its answer replaces the draft. */}
      <fieldset disabled={view.busy || view.waiting?.status === "pending"} className="space-y-6">
        <SharedFolders view={view} policy={view.draft} pickFolder={pickFolder} />
        <Limits view={view} policy={view.draft} />
      </fieldset>
      <SaveBar view={view} />
    </div>
  );
}

const OUTCOME: Record<string, string> = {
  approved: "Approved on this machine: applied.",
  rejected: "Not approved: nothing changed.",
  gone: "No longer waiting (it expired or was replaced): nothing changed.",
};

/** A change that widens what is shared waits for approval in the satellite's own window. */
function WaitingNotice({ view }: { view: SatelliteSettingsView }) {
  const waiting = view.waiting;
  if (!waiting) return null;
  if (waiting.status !== "pending") {
    return (
      <p role="status" className="flex items-center gap-2 text-xs text-muted">
        {OUTCOME[waiting.status]}
        <button type="button" className="underline" onClick={view.dismissWaiting}>
          OK
        </button>
      </p>
    );
  }
  return (
    <section role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-border p-3 text-xs">
      <Hourglass size={13} className="text-muted" aria-hidden />
      <span className="flex-1">
        This shares more than before: approve it in this satellite&apos;s own window, on this machine.
      </span>
      {waiting.confirm_url && (
        <a className={BUTTON} href={waiting.confirm_url} target="_blank" rel="noopener noreferrer">
          <ExternalLink size={13} /> Review and approve
        </a>
      )}
    </section>
  );
}

function LinkCard({ view, gatewayLink }: { view: SatelliteSettingsView; gatewayLink: boolean }) {
  const s = view.state!;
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
        {gatewayLink && (
          <a className="underline" href={s.gateway_ui} target="_blank" rel="noopener noreferrer">
            Open the gateway
          </a>
        )}
      </p>
      <div className="flex justify-end">
        {s.paused ? (
          <button type="button" className={BUTTON} disabled={view.busy} onClick={view.resume}>
            <Play size={13} /> Resume sharing
          </button>
        ) : (
          <button type="button" className={BUTTON} disabled={view.busy} onClick={view.pause}>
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

function SharedFolders({ view, policy, pickFolder }: { view: SatelliteSettingsView; policy: Policy; pickFolder?: PickFolder }) {
  const set = view.setDraft;
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold">Shared folders</h2>
      {view.state!.policy_error && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {view.state!.policy_error} Fix it below and save.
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
      <AddFolder view={view} policy={policy} pickFolder={pickFolder} />
    </section>
  );
}

function AddFolder({ view, policy, pickFolder }: { view: SatelliteSettingsView; policy: Policy; pickFolder?: PickFolder }) {
  const [path, setPath] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const check = view.checkPath;
  useEffect(() => {
    if (!path.trim()) return setProblem(null);
    const timer = setTimeout(() => {
      check(path.trim()).then((r) => setProblem(r.problem), (e: unknown) => setProblem(errorMessage(e)));
    }, 250);
    return () => clearTimeout(timer);
  }, [path, check]);
  const add = (chosen: string) => {
    view.setDraft(addRoot(policy, chosen));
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
      {pickFolder && (
        <button
          type="button"
          className={BUTTON}
          onClick={() => void pickFolder().then((chosen) => chosen && add(chosen))}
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

function Limits({ view, policy }: { view: SatelliteSettingsView; policy: Policy }) {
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
              onChange={(e) => view.setDraft({ ...policy, [key]: Number(e.target.value) })}
            />
            {problem && <span className="col-span-2 text-amber-700 dark:text-amber-400">{problem}</span>}
          </label>
        );
      })}
    </section>
  );
}

function SaveBar({ view }: { view: SatelliteSettingsView }) {
  // Asked on the page, never window.confirm (blocked in some windows).
  const [confirming, setConfirming] = useState(false);
  const invalid = (Object.keys(LIMITS) as LimitKey[]).some((k) => limitProblem(k, view.draft![k]));
  const save = () => {
    if (view.wouldRemoveAll && !confirming) return setConfirming(true);
    setConfirming(false);
    view.save();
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
        {view.error && <p className="flex-1 text-xs text-red-500">{view.error}</p>}
        <span className="text-xs text-muted break-all">{view.state!.policy_file}</span>
        <button type="button" className="text-xs underline" disabled={!view.changed || view.busy} onClick={view.discard}>
          Discard
        </button>
        <button type="button" className={BUTTON} disabled={!view.savable || invalid || view.busy} onClick={save}>
          {confirming ? "Stop sharing everything" : "Save"}
        </button>
      </div>
    </footer>
  );
}
