import { useState } from "react";
import { Loader2 } from "lucide-react";
import { api } from "../lib/api";
import type { Workspace } from "../lib/types";
import { folderName, type NewWorkspaceKind } from "../lib/newWorkspace";

const INPUT =
  "mt-1 w-full bg-surface border border-border rounded px-2 py-1.5 text-sm outline-none focus:border-accent";

const KINDS: { kind: NewWorkspaceKind; label: string; help: string }[] = [
  {
    kind: "git",
    label: "Git repository",
    help:
      "Clones the repository into a local working copy. Uses your configured GitHub " +
      "token for private repos. Requires git on the server.",
  },
  {
    kind: "local",
    label: "New folder",
    help:
      "Creates an empty folder for file authoring. No git — just view and edit files. " +
      "You can use the workspace filesystem tools on it too.",
  },
  {
    kind: "folder",
    label: "Existing folder",
    help:
      "Opens a folder already on this machine, in place: files are edited where they are, " +
      "and removing the workspace leaves the folder on disk. A git repository gets the " +
      "git tools on its current branch.",
  },
];

function KindPicker({
  kind,
  onChange,
}: {
  kind: NewWorkspaceKind;
  onChange: (kind: NewWorkspaceKind) => void;
}) {
  return (
    <div className="flex gap-1 rounded border border-border p-0.5 bg-surface text-sm">
      {KINDS.map((k) => (
        <button
          key={k.kind}
          type="button"
          onClick={() => onChange(k.kind)}
          aria-pressed={kind === k.kind}
          className={`flex-1 rounded px-2 py-1 ${
            kind === k.kind ? "bg-accent text-white" : "text-muted hover:text-text"
          }`}
        >
          {k.label}
        </button>
      ))}
    </div>
  );
}

function GitFields({
  repoUrl,
  setRepoUrl,
  branch,
  setBranch,
}: {
  repoUrl: string;
  setRepoUrl: (v: string) => void;
  branch: string;
  setBranch: (v: string) => void;
}) {
  return (
    <>
      <label className="block text-sm">
        <span className="text-muted">Repository URL (HTTPS)</span>
        <input
          className={`${INPUT} font-mono`}
          value={repoUrl}
          onChange={(e) => setRepoUrl(e.target.value)}
          placeholder="https://github.com/owner/repo.git"
        />
      </label>
      <label className="block text-sm">
        <span className="text-muted">Branch</span>
        <input className={INPUT} value={branch} onChange={(e) => setBranch(e.target.value)} />
      </label>
    </>
  );
}

function useCreateWorkspaceForm(onCreated: (workspace: Workspace) => void) {
  const [kind, setKind] = useState<NewWorkspaceKind>("git");
  const [name, setName] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const [folder, setFolder] = useState("");
  const [branch, setBranch] = useState("main");
  const [subdir, setSubdir] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit =
    kind === "folder"
      ? folder.trim().length > 0
      : name.trim().length > 0 && (kind !== "git" || repoUrl.trim().length > 0);

  function request(): Promise<Workspace> {
    const sub = subdir.trim() || null;
    if (kind === "folder") {
      return api.workspaces.attach({ path: folder.trim(), name: name.trim() || null, subdir: sub });
    }
    if (kind === "git") {
      return api.workspaces.create({
        name: name.trim(),
        kind: "git",
        repo_url: repoUrl.trim(),
        branch: branch.trim() || "main",
        subdir: sub,
      });
    }
    return api.workspaces.create({ name: name.trim(), kind: "local" });
  }

  async function submit(): Promise<void> {
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    try {
      onCreated(await request());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return {
    kind, setKind, name, setName, repoUrl, setRepoUrl, folder, setFolder,
    branch, setBranch, subdir, setSubdir, busy, error, canSubmit, submit,
  };
}

export function CreateWorkspaceModal({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (workspace: Workspace) => void;
}) {
  const f = useCreateWorkspaceForm(onCreated);
  const help = KINDS.find((k) => k.kind === f.kind)?.help;
  const namePlaceholder =
    f.kind === "folder" ? folderName(f.folder) || "Folder name" : f.kind === "git" ? "Team handbook" : "Scratch notes";

  return (
    <div
      className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-[30rem] max-w-[92vw] rounded-lg border border-border bg-bg shadow-xl p-5 space-y-3">
        <h2 className="font-medium">New workspace</h2>
        <KindPicker kind={f.kind} onChange={f.setKind} />
        <p className="text-xs text-muted">{help}</p>
        {f.kind === "folder" && (
          <label className="block text-sm">
            <span className="text-muted">Folder path</span>
            <input
              className={`${INPUT} font-mono`}
              value={f.folder}
              onChange={(e) => f.setFolder(e.target.value)}
              placeholder="~/Documents/notes"
              autoFocus
            />
          </label>
        )}
        <label className="block text-sm">
          <span className="text-muted">Name{f.kind === "folder" && " (optional)"}</span>
          <input
            className={INPUT}
            value={f.name}
            onChange={(e) => f.setName(e.target.value)}
            placeholder={namePlaceholder}
            autoFocus={f.kind !== "folder"}
          />
        </label>
        {f.kind === "git" && (
          <GitFields
            repoUrl={f.repoUrl}
            setRepoUrl={f.setRepoUrl}
            branch={f.branch}
            setBranch={f.setBranch}
          />
        )}
        {f.kind !== "local" && (
          <label className="block text-sm">
            <span className="text-muted">Subdirectory (optional)</span>
            <input
              className={`${INPUT} font-mono`}
              value={f.subdir}
              onChange={(e) => f.setSubdir(e.target.value)}
              placeholder="docs/"
            />
          </label>
        )}
        {f.error && <p className="text-sm text-red-500">{f.error}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <button
            className="px-3 py-1.5 rounded border border-border text-sm hover:bg-surface"
            onClick={onClose}
            disabled={f.busy}
          >
            Cancel
          </button>
          <button
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-accent text-white text-sm disabled:opacity-50"
            onClick={() => void f.submit()}
            disabled={f.busy || !f.canSubmit}
          >
            {f.busy && <Loader2 size={14} className="animate-spin" />}
            {f.kind === "git" ? "Clone" : f.kind === "folder" ? "Open folder" : "Create"}
          </button>
        </div>
      </div>
    </div>
  );
}
