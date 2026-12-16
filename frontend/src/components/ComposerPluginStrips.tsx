import { composerPluginStore, type ConversationRef } from "../lib/composerPlugins";
import { useStoreVersion } from "../lib/externalStore";
import { identityKey } from "../lib/identityKey";
import { useConversationRef } from "../lib/useConversationRef";
import { PluginBoundary } from "./PluginBoundary";

/** The plugins' strips above a conversation's composer (#634), each its own. */
export function ComposerPluginStrips({ conversation }: { conversation: ConversationRef }) {
  useStoreVersion(composerPluginStore);
  const ref = useConversationRef(conversation);
  return (
    <>
      {composerPluginStore.all().map(({ id: pluginId, Strip }) =>
        Strip ? (
          <PluginBoundary
            key={`${pluginId}:${identityKey(Strip)}`}
            what={`the composer strip of plugin "${pluginId}"`}
          >
            <Strip conversation={ref} />
          </PluginBoundary>
        ) : null,
      )}
    </>
  );
}
