import { RefreshCw } from "lucide-react";

/** The open file changed on disk while it had unsaved edits, which are kept. */
export function DiskChangeNotice({ onReload }: { onReload: () => void }) {
  return (
    <div
      className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2 text-sm bg-amber-500/10 border-b border-border"
      role="status"
    >
      <RefreshCw size={15} className="shrink-0 text-amber-600 dark:text-amber-400" />
      <span className="min-w-0 flex-1">
        <span className="font-medium">This file changed on disk</span>
        <span className="text-muted"> — your unsaved edits are kept. Saving overwrites the new version.</span>
      </span>
      <button className="rounded border border-border px-2.5 py-1 text-xs hover:bg-surface" onClick={onReload}>
        Reload from disk
      </button>
    </div>
  );
}
