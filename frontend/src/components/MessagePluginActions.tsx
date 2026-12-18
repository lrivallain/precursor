import { useMemo } from "react";
import type { ConversationRef } from "../lib/composerPlugins";
import { useStoreVersion } from "../lib/externalStore";
import { identityKey } from "../lib/identityKey";
import {
  messageActionStore,
  messageActionsFor,
  isActive,
  runMessageAction,
  type ActionMessage,
  type MessageAction,
} from "../lib/messageActions";
import type { OverlayHost } from "../lib/plugins";
import type { Message } from "../lib/types";
import { useOverlayHost } from "../lib/useOverlayHost";
import { PluginActionButton } from "./PluginActionButton";
import { PluginBoundary } from "./PluginBoundary";

/** The plugins' buttons in a persisted message's action bar (#682), each its own. */
export function MessagePluginActions({ message, conversation }: { message: Message; conversation: ConversationRef }) {
  useStoreVersion(messageActionStore);
  const { id, public_id: publicId = "", role, kind = null, content } = message;
  const { kind: convKind, id: convId, publicId: convPublicId } = conversation;
  const target = useMemo<ActionMessage>(
    () => ({ id, publicId, role, kind, content, conversation: { kind: convKind, id: convId, publicId: convPublicId } }),
    [id, publicId, role, kind, content, convKind, convId, convPublicId],
  );
  // Local notices and optimistic rows have no id a plugin could act on.
  if (id <= 0 || !publicId) return null;
  const shown = messageActionsFor(target, messageActionStore.all());
  if (shown.length === 0) return null;
  return <Buttons actions={shown} message={target} />;
}

// Split off so a message no plugin acts on doesn't follow the route.
function Buttons({ actions, message }: { actions: MessageAction[]; message: ActionMessage }) {
  const host = useOverlayHost();
  return (
    <>
      {actions.map((action) => (
        <PluginBoundary key={`${action.id}:${identityKey(action)}`} what={`the message action "${action.id}"`}>
          <ActionButton action={action} message={message} host={host} />
        </PluginBoundary>
      ))}
    </>
  );
}

function ActionButton({ action, message, host }: { action: MessageAction; message: ActionMessage; host: OverlayHost }) {
  const { label, icon: Icon } = action;
  const active = isActive(action, message);
  return (
    <PluginActionButton
      label={label}
      className={`p-1 rounded-full hover:text-accent ${active ? "text-accent" : "text-muted"}`}
      pressed={action.active ? active : undefined}
      run={() => runMessageAction(action, message, host)}
    >
      <Icon size={12} />
    </PluginActionButton>
  );
}
