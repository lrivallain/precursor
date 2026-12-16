/**
 * Plugins that join a conversation's composer (#634): a strip right above it,
 * for live state the transcript doesn't keep (what a voice session hears, the
 * tool at work), and a send override, so typed text can go to the plugin while
 * it is active for that conversation instead of starting an assistant turn.
 * Plugins can also add icon buttons to the composer's toolbar (#656).
 *
 * Registered from a plugin's frontend bundle through `@precursor/host`; plugin
 * bundles load after the app has rendered, so the list is a store.
 */

import type { ComponentType } from "react";
import { VersionedStore } from "./externalStore";
import type { OverlayHost } from "./plugins";

/** The conversation a composer belongs to. */
export interface ConversationRef {
  kind: "topic" | "chat";
  id: number;
  publicId: string;
}

export interface ComposerStripProps {
  conversation: ConversationRef;
  /**
   * Opens a topic, chat, agent or section (#663). An older host doesn't pass
   * it: reach it as `host?.openTopic?.(…)`.
   */
  host?: OverlayHost;
}

/** An icon button a plugin adds to the composer's toolbar, next to the microphone (#656). */
export interface ComposerAction {
  /** Unique within its plugin. */
  id: string;
  /** Tooltip (`data-tooltip`) and accessible name. */
  label: string;
  icon: ComponentType<{ size?: number; className?: string }>;
  /**
   * Runs on click or keyboard activation, with the composer's conversation and
   * a host that opens a topic, chat, agent or section (#663; an older host
   * doesn't pass it).
   */
  run: (conversation: ConversationRef, host?: OverlayHost) => void | Promise<void>;
  /** Hidden where it doesn't apply; shown everywhere when omitted. */
  visible?: (conversation: ConversationRef) => boolean;
}

export interface ComposerPlugin {
  /** Unique; registering the same id again replaces the earlier entry. */
  id: string;
  /**
   * Rendered above the composer of every topic and chat. Return `null` for a
   * conversation the plugin has nothing to show for (most of them).
   */
  Strip?: ComponentType<ComposerStripProps>;
  /**
   * Offered the typed text before the normal send. Return `true` when the
   * plugin took it: the composer is cleared and no assistant turn starts.
   * Return `false` (not active for this conversation) to let the normal send
   * run. Slash commands and messages carrying attachments are never offered.
   */
  onSend?: (text: string, conversation: ConversationRef) => boolean | Promise<boolean>;
  /** Icon buttons in the toolbar of every topic's and chat's composer, in this order. */
  actions?: readonly ComposerAction[];
}

class ComposerPluginStore extends VersionedStore {
  private readonly plugins = new Map<string, ComposerPlugin>();
  private list: readonly ComposerPlugin[] = [];

  register(plugin: ComposerPlugin): () => void {
    this.plugins.set(plugin.id, plugin);
    this.changed();
    return () => {
      if (this.plugins.get(plugin.id) !== plugin) return;
      this.plugins.delete(plugin.id);
      this.changed();
    };
  }

  /** In registration order: the first `onSend` to take a message wins. */
  all(): readonly ComposerPlugin[] {
    return this.list;
  }

  private changed(): void {
    this.list = [...this.plugins.values()];
    this.notify();
  }
}

export const composerPluginStore = new ComposerPluginStore();

/**
 * Join the composer of every conversation. Call at module scope from the
 * plugin's entry; the returned function unregisters (hot reload, tests).
 */
export function registerComposerPlugin(plugin: ComposerPlugin): () => void {
  return composerPluginStore.register(plugin);
}

/**
 * Whether a send could go to a plugin: some plugin takes sends, and the draft
 * is plain text (a command runs in the app, and only an assistant turn reads
 * attachments).
 */
export function mayHandOff(
  text: string,
  { attachments, command }: { attachments: boolean; command: boolean },
  plugins: readonly ComposerPlugin[] = composerPluginStore.all(),
): boolean {
  return text.trim() !== "" && !attachments && !command && plugins.some((p) => p.onSend);
}

/**
 * Offer `text` to the plugins in turn; `true` once one took it. A handler that
 * throws counts as declining, so a broken plugin can't swallow a message.
 */
export async function handOffToPlugins(
  text: string,
  conversation: ConversationRef,
  plugins: readonly ComposerPlugin[] = composerPluginStore.all(),
): Promise<boolean> {
  for (const plugin of plugins) {
    if (!plugin.onSend) continue;
    try {
      if (await plugin.onSend(text, conversation)) return true;
    } catch (err) {
      console.error(`Precursor: composer plugin "${plugin.id}" failed to take a message`, err);
    }
  }
  return false;
}
