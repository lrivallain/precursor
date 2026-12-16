import { useSyncExternalStore } from "react";
import { Modal } from "./Modal";
import { pluginShortcutChanges, pluginShortcutGroups, pluginShortcuts } from "../lib/pluginShortcuts";
import type { SectionPlugin } from "../lib/plugins";
import { currentShortcutContext, shortcutGroups, type ShortcutContext, type ShortcutGroup } from "../lib/shortcuts";

interface Props {
  onClose: () => void;
  /** Defaults to this window: browser tab or installed app, macOS or not. */
  context?: ShortcutContext;
  /** The enabled plugin sections, which name and order the plugins' groups. */
  sections?: SectionPlugin[];
}

const SEPARATORS = new Set(["or", "then"]);

function contextLabel({ mac, installed }: ShortcutContext): string {
  const os = mac ? "macOS" : "Windows and Linux";
  const keys = mac ? "⌘T, ⌘W, ⌘1…9 and ⌃Tab" : "Ctrl+T, Ctrl+W, Ctrl+1…9 and Ctrl+Tab";
  return installed ? `The installed app on ${os}.` : `A browser tab on ${os}: the browser keeps ${keys}, so tabs use the t keys.`;
}

const NO_SECTIONS: SectionPlugin[] = [];

/**
 * Every keyboard shortcut that applies here, grouped, plugins' after core's;
 * opened with `?`, ⌘K or the persona menu. Follows plugins registering and
 * unregistering theirs while it is open.
 */
export function ShortcutsHelp({ onClose, context = currentShortcutContext(), sections = NO_SECTIONS }: Props) {
  useSyncExternalStore(pluginShortcutChanges.subscribe, pluginShortcutChanges.getVersion);
  const groups: ShortcutGroup<string>[] = [
    ...shortcutGroups(context),
    ...pluginShortcutGroups(pluginShortcuts(), { enabled: sections }, context.mac),
  ].filter((group) => group.entries.length > 0);
  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      padded
      labelledBy="shortcuts-title"
      panelClassName="w-full max-w-2xl max-h-[85vh] overflow-y-auto rounded-2xl border border-border bg-bg p-5 shadow-xl"
    >
      <h2 id="shortcuts-title" className="text-base font-semibold">
        Keyboard shortcuts
      </h2>
      <p className="mt-1 text-xs text-muted">{contextLabel(context)}</p>
      <div className="mt-4 grid gap-5 sm:grid-cols-2">
        {groups.map((group, g) => (
          <section key={`${g}:${group.title}`}>
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-muted">{group.title}</h3>
            <ul className="mt-2 flex flex-col gap-1.5">
              {group.entries.map((entry) => (
                <li key={entry.id} data-shortcut={entry.id} className="flex items-center justify-between gap-4 text-sm">
                  <span>{entry.description}</span>
                  <span className="flex shrink-0 items-center gap-1">
                    {entry.keys.map((key, i) =>
                      SEPARATORS.has(key) ? (
                        <span key={i} className="px-0.5 text-[11px] text-muted">
                          {key}
                        </span>
                      ) : (
                        <kbd key={i} className="rounded border border-border px-1.5 py-0.5 text-[11px] font-medium text-muted">
                          {key}
                        </kbd>
                      ),
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Modal>
  );
}
