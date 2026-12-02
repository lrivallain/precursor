import { MessageSquare, RotateCcw, Search, X } from "lucide-react";
import { openChatById, openTopic } from "../lib/sideChats";
import type { WorkspaceFileNode } from "../lib/types";

const rowButton = "p-0.5 rounded hover:bg-bg text-muted hover:text-text";

// A canvas folder's own row buttons (#556): open its conversation, and drop
// the name the user gave it to go back to the conversation's title.
export function CanvasFolderActions({
  node,
  onResetName,
}: {
  node: WorkspaceFileNode;
  onResetName: () => void;
}) {
  const conversation = node.conversation;
  return (
    <>
      {conversation && (
        <button
          className={rowButton}
          aria-label={`Open the ${conversation.kind} ${conversation.title}`}
          data-tooltip={`Open the ${conversation.kind}`}
          onClick={(e) => {
            e.stopPropagation();
            if (conversation.kind === "topic") openTopic(conversation.id);
            else void openChatById(conversation.id);
          }}
        >
          <MessageSquare size={13} />
        </button>
      )}
      {node.custom_name && (
        <button
          className={rowButton}
          aria-label={`Reset the name of ${node.display_name}`}
          data-tooltip={conversation ? "Go back to the conversation's title" : "Clear the name"}
          onClick={(e) => {
            e.stopPropagation();
            onResetName();
          }}
        >
          <RotateCcw size={13} />
        </button>
      )}
    </>
  );
}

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
