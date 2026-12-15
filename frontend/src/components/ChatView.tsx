import { Loader2 } from "lucide-react";
import { api } from "../lib/api";
import { useEmbeddedChat } from "../lib/useEmbeddedChat";
import { ChatSessionPanel } from "./ChatSessionPanel";

export interface ChatViewProps {
  /** The chat's public id (`Chat.public_id`). */
  publicId: string;
  /** Show the usage rail beside the transcript (when the user's setting has it on). Off by default. */
  stats?: boolean;
  /** The chat was archived from its composer (`/archive`). */
  onArchived?: () => void;
}

/**
 * A chat by its public id, in the same view the Chats section shows it
 * (transcript, streaming, tool calls, approvals, canvases, composer), for a
 * plugin section to embed (#634). It reads and writes no route: links in it
 * open the chat's own permalink, and the composer's state is the chat's own,
 * shared with any other view of it.
 */
export function ChatView({ publicId, stats = false, onArchived }: ChatViewProps) {
  const { chat, error, reloadSignal, refresh, retry } = useEmbeddedChat(publicId);
  if (error) {
    return (
      <div className="flex flex-col items-center gap-3 p-8 text-sm" role="alert">
        <p className="text-red-500">{error}</p>
        <button type="button" className="rounded border border-border px-3 py-1 hover:bg-surface" onClick={retry}>
          Try again
        </button>
      </div>
    );
  }
  if (!chat) {
    return (
      <div className="flex items-center justify-center gap-2 p-8 text-sm text-muted" role="status">
        <Loader2 size={16} className="animate-spin" /> Opening the chat…
      </div>
    );
  }
  return (
    <ChatSessionPanel
      key={chat.id}
      chat={chat}
      hideStats={!stats}
      reloadSignal={reloadSignal}
      onChatUpdated={() => void refresh()}
      onArchived={onArchived ?? (() => void refresh())}
      onSetRole={async (role) => {
        await api.chats.update(chat.id, { role });
        await refresh();
      }}
    />
  );
}
