/**
 * Which plugin actions a composer's toolbar shows (#656), and running one so
 * that a broken plugin can't break the composer.
 */

import type { ComposerAction, ComposerPlugin, ConversationRef } from "./composerPlugins";

/** One button of the toolbar: an action and the plugin it came from. */
export interface ShownComposerAction {
  /** Unique across plugins: `pluginId:actionId`. */
  key: string;
  pluginId: string;
  action: ComposerAction;
}

/**
 * The actions to show for `conversation`, in plugin registration order then
 * each plugin's own order. A `visible` that throws hides its action (logged);
 * a duplicate id within a plugin keeps the first.
 */
export function composerActionsFor(
  conversation: ConversationRef,
  plugins: readonly ComposerPlugin[],
): ShownComposerAction[] {
  const shown: ShownComposerAction[] = [];
  const seen = new Set<string>();
  for (const plugin of plugins) {
    for (const action of plugin.actions ?? []) {
      const key = `${plugin.id}:${action.id}`;
      if (seen.has(key) || !isVisible(plugin.id, action, conversation)) continue;
      seen.add(key);
      shown.push({ key, pluginId: plugin.id, action });
    }
  }
  return shown;
}

function isVisible(pluginId: string, action: ComposerAction, conversation: ConversationRef): boolean {
  if (!action.visible) return true;
  try {
    return action.visible(conversation);
  } catch (err) {
    console.error(`Precursor: composer action "${pluginId}:${action.id}" failed to say whether it shows`, err);
    return false;
  }
}

/** Run an action; a throw or a rejected promise is logged and goes no further. */
export async function runComposerAction(
  { pluginId, action }: Pick<ShownComposerAction, "pluginId" | "action">,
  conversation: ConversationRef,
): Promise<void> {
  try {
    await action.run(conversation);
  } catch (err) {
    console.error(`Precursor: composer action "${pluginId}:${action.id}" failed`, err);
  }
}
