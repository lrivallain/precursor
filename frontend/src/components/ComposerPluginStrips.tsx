import { Component, useMemo, type ComponentType, type ReactNode } from "react";
import { composerPluginStore, type ComposerStripProps, type ConversationRef } from "../lib/composerPlugins";
import { useStoreVersion } from "../lib/externalStore";

/** A plugin's strip that throws renders nothing rather than taking the composer down. */
class StripBoundary extends Component<{ id: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: unknown): void {
    console.error(`Precursor: the composer strip of plugin "${this.props.id}" failed`, error);
  }

  render(): ReactNode {
    return this.state.failed ? null : this.props.children;
  }
}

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
          <StripBoundary key={`${pluginId}:${stripKey(Strip)}`} id={pluginId}>
            <Strip conversation={ref} />
          </StripBoundary>
        ) : null,
      )}
    </>
  );
}
