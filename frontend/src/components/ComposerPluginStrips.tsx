import { useMemo, type ComponentType } from "react";
import { composerPluginStore, type ComposerStripProps, type ConversationRef } from "../lib/composerPlugins";
import { useStoreVersion } from "../lib/externalStore";
import { PluginBoundary } from "./PluginBoundary";

// One key per strip component, so one registered again (a fixed build, hot
// reload) gets a fresh boundary instead of the failed one.
const stripKeys = new WeakMap<ComponentType<ComposerStripProps>, number>();
let nextStripKey = 0;
function stripKey(Strip: ComponentType<ComposerStripProps>): number {
  let key = stripKeys.get(Strip);
  if (key === undefined) stripKeys.set(Strip, (key = nextStripKey++));
  return key;
}

/** The plugins' strips above a conversation's composer (#634), each its own. */
export function ComposerPluginStrips({ conversation }: { conversation: ConversationRef }) {
  useStoreVersion(composerPluginStore);
  const { kind, id, publicId } = conversation;
  // Stable while the conversation is, so a strip can depend on it in an effect.
  const ref = useMemo<ConversationRef>(() => ({ kind, id, publicId }), [kind, id, publicId]);
  return (
    <>
      {composerPluginStore.all().map(({ id: pluginId, Strip }) =>
        Strip ? (
          <PluginBoundary
            key={`${pluginId}:${stripKey(Strip)}`}
            what={`the composer strip of plugin "${pluginId}"`}
          >
            <Strip conversation={ref} />
          </PluginBoundary>
        ) : null,
      )}
    </>
  );
}
