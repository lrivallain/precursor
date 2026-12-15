import { Component, type ReactNode } from "react";
import { composerPluginStore, type ConversationRef } from "../lib/composerPlugins";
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

/** The plugins' strips above a conversation's composer (#634), each its own. */
export function ComposerPluginStrips({ conversation }: { conversation: ConversationRef }) {
  useStoreVersion(composerPluginStore);
  return (
    <>
      {composerPluginStore.all().map(({ id, Strip }) =>
        Strip ? (
          <StripBoundary key={id} id={id}>
            <Strip conversation={conversation} />
          </StripBoundary>
        ) : null,
      )}
    </>
  );
}
