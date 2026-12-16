/**
 * Which plugin actions a composer's toolbar shows (#656), and running one so
 * that a broken plugin can't break the composer.
 */

import type { ComposerAction, ComposerPlugin, ConversationRef } from "./composerPlugins";
import type { OverlayHost } from "./plugins";

/** One button of the toolbar: an action and the plugin it came from. */
export interface ShownComposerAction {
  /** Unique across plugins (a React key). */
  key: string;
  pluginId: string;
  action: ComposerAction;
}

/** How an action is named in the console. */
export function actionName({ pluginId, action }: Pick<ShownComposerAction, "pluginId" | "action">): string {
  return `${pluginId}:${action.id}`;
}

/**
 * The actions to show for `conversation`, in plugin registration order then
 * each plugin's own order. A `visible` that throws hides its action, and so
 * does a malformed entry (plugin bundles aren't type-checked against the
 * host); both are logged. A duplicate id within a plugin keeps the first.
 */
export function composerActionsFor(
  conversation: ConversationRef,
  plugins: readonly ComposerPlugin[],
): ShownComposerAction[] {
  const shown: ShownComposerAction[] = [];
  for (const plugin of plugins) {
    const seen = new Set<string>();
    for (const action of wellFormed(plugin)) {
      if (seen.has(action.id)) continue;
      seen.add(action.id);
      const entry = { key: JSON.stringify([plugin.id, action.id]), pluginId: plugin.id, action };
      if (isVisible(entry, conversation)) shown.push(entry);
    }
  }
  return shown;
}

// Composers re-render on every streamed token: say each problem once.
const reported = new WeakSet<object>();
function reportOnce(target: object, ...args: unknown[]): void {
  if (reported.has(target)) return;
  reported.add(target);
  console.error(...args);
}

function wellFormed(plugin: ComposerPlugin): ComposerAction[] {
  const actions: unknown = plugin.actions;
  if (actions === undefined) return [];
  if (!Array.isArray(actions)) {
    reportOnce(plugin, `Precursor: composer plugin "${plugin.id}" has \`actions\` that isn't an array; ignored`);
    return [];
  }
  return actions.filter((action: unknown): action is ComposerAction => {
    const ok =
      typeof action === "object" && action !== null
      && typeof (action as ComposerAction).id === "string"
      && typeof (action as ComposerAction).run === "function"
      && (action as ComposerAction).icon != null;
    if (!ok) {
      const target = typeof action === "object" && action !== null ? action : plugin;
      reportOnce(target, `Precursor: composer plugin "${plugin.id}" has a malformed action; ignored`, action);
    }
    return ok;
  });
}

function isVisible(entry: ShownComposerAction, conversation: ConversationRef): boolean {
  if (!entry.action.visible) return true;
  try {
    return entry.action.visible(conversation);
  } catch (err) {
    reportOnce(entry.action, `Precursor: composer action "${actionName(entry)}" failed to say whether it shows`, err);
    return false;
  }
}

/** Run an action; a throw or a rejected promise is logged and goes no further. */
export async function runComposerAction(
  shown: Pick<ShownComposerAction, "pluginId" | "action">,
  conversation: ConversationRef,
  host: OverlayHost,
): Promise<void> {
  try {
    await shown.action.run(conversation, host);
  } catch (err) {
    console.error(`Precursor: composer action "${actionName(shown)}" failed`, err);
  }
}
