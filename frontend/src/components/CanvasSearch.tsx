import { Search, X } from "lucide-react";

const rowButton = "p-0.5 rounded hover:bg-bg text-muted hover:text-text";

// The search field above the canvas tree: by folder name, conversation title
// or canvas file name.
export function CanvasSearch({ query, onChange }: { query: string; onChange: (q: string) => void }) {
  return (
    <div className="mx-2 mb-1 flex items-center gap-1.5 rounded border border-border bg-bg px-1.5 py-0.5">
      <Search size={13} className="shrink-0 text-muted" />
      <input
        type="text"
        spellCheck={false}
        value={query}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onChange("");
        }}
        placeholder="Search canvases"
        aria-label="Search canvases"
        className="min-w-0 flex-1 bg-transparent py-0.5 text-sm outline-none"
      />
      {query && (
        <button className={rowButton} aria-label="Clear the search" onClick={() => onChange("")}>
          <X size={13} />
        </button>
      )}
    </div>
  );
}
