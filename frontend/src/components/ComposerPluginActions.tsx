import { useState } from "react";
import { actionName, composerActionsFor, runComposerAction, type ShownComposerAction } from "../lib/composerActions";
import { useComposerCompact } from "../lib/composerCompact";
import { composerPluginStore, type ConversationRef } from "../lib/composerPlugins";
import { useStoreVersion } from "../lib/externalStore";
import { identityKey } from "../lib/identityKey";
import { useConversationRef } from "../lib/useConversationRef";
import type { OverlayHost } from "../lib/plugins";
import { useOverlayHost } from "../lib/useOverlayHost";
import { PluginBoundary } from "./PluginBoundary";

/** The plugins' buttons in a conversation's composer toolbar (#656), each its own. */
export function ComposerPluginActions({ conversation }: { conversation: ConversationRef }) {
  useStoreVersion(composerPluginStore);
  const ref = useConversationRef(conversation);
  const host = useOverlayHost();
  return (
    <>
      {composerActionsFor(ref, composerPluginStore.all()).map((shown) => (
        <PluginBoundary
          key={`${shown.key}:${identityKey(shown.action)}`}
          what={`the composer action "${actionName(shown)}"`}
        >
          <ActionButton shown={shown} conversation={ref} host={host} />
        </PluginBoundary>
      ))}
    </>
  );
}

function ActionButton({
  shown,
  conversation,
  host,
}: {
  shown: ShownComposerAction;
  conversation: ConversationRef;
  host: OverlayHost;
}) {
  const compact = useComposerCompact();
  // Held until the run settles, so a double click doesn't start the same thing
  // twice. aria-disabled rather than disabled: a disabled button drops the
  // keyboard focus that just activated it.
  const [busy, setBusy] = useState(false);
  const { label, icon: Icon } = shown.action;
  return (
    <button
      type="button"
      onClick={() => {
        if (busy) return;
        setBusy(true);
        void runComposerAction(shown, conversation, host).finally(() => setBusy(false));
      }}
      aria-disabled={busy || undefined}
      className={`${compact ? "p-1.5" : "p-2"} rounded-lg text-muted hover:text-text hover:bg-bg aria-disabled:opacity-40`}
      aria-label={label}
      data-tooltip={label}
    >
      <Icon size={18} />
    </button>
  );
}
