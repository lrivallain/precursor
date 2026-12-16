/**
 * Read/write a plugin's own settings blob.
 *
 * Core stores one opaque JSON object per plugin and never looks inside, so a
 * plugin's settings panel and its backend agree on the shape without core
 * having to know it. `usePluginSettings` is the hook a panel wants: it loads
 * once, tracks a draft, and saves the whole document.
 *
 * Inside the Settings panel the draft joins the panel's form (#667): it is held
 * by the panel's `PluginDrafts`, the footer's Save writes it, and closing with
 * it pending asks first. `sharedSave` tells the page so, to hide its own button.
 */

import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { api, apiErrorMessage } from "./api";
import { isDraftDirty, needsLoad, type PluginDraft, type PluginDrafts, type PluginValues } from "./pluginDrafts";

export interface PluginSettingsState<T> {
  /** `null` until the first load resolves. */
  value: T | null;
  setValue: (next: T) => void;
  save: () => Promise<void>;
  saving: boolean;
  error: string | null;
  /** Whether the draft differs from what was last loaded or saved. */
  dirty: boolean;
  /**
   * True when the Settings panel's own Save writes this draft, so the page
   * needn't draw a Save button. `save()` still works either way.
   */
  sharedSave: boolean;
}

/** Set by the Settings panel around a plugin's settings page. */
export interface PluginSettingsScopeValue {
  drafts: PluginDrafts;
  /** The page's label, naming its save errors in the footer. */
  label: string;
  /** The page's id, to drop the drafts it used if it fails (#672). */
  pageId: string;
}

export const PluginSettingsScope = createContext<PluginSettingsScopeValue | null>(null);

export function usePluginSettings<T extends Record<string, unknown>>(
  pluginId: string,
  defaults: T,
): PluginSettingsState<T> {
  const scope = useContext(PluginSettingsScope);
  const local = useOwnDraft(scope ? null : pluginId, defaults);
  const shared = useSharedDraft(scope, pluginId, defaults);
  return shared ?? local;
}

const noSubscribe = (): (() => void) => () => {};
const noVersion = (): number => 0;

// The draft held by the Settings panel; `null` outside it.
function useSharedDraft<T extends Record<string, unknown>>(
  scope: PluginSettingsScopeValue | null,
  pluginId: string,
  defaults: T,
): PluginSettingsState<T> | null {
  const drafts = scope?.drafts ?? null;
  useSyncExternalStore(drafts?.subscribe ?? noSubscribe, drafts?.getSnapshot ?? noVersion);
  const label = scope?.label ?? pluginId;
  // Recorded during render (idempotent, no notify), so a page that throws on
  // its first render still has the drafts it read dropped (#672).
  drafts?.use(scope?.pageId ?? pluginId, pluginId);

  useEffect(
    // A draft kept from an earlier visit to this tab wins over a reload,
    // unless its load failed and it is still untouched.
    () => (drafts && needsLoad(drafts.get(pluginId)) ? loadDraft(drafts, pluginId, label, defaults) : undefined),
    // `defaults` is a literal at the call site; see `useOwnDraft`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [drafts, pluginId],
  );

  const setValue = useCallback(
    (next: T) => drafts?.edit(pluginId, nextValue(next, drafts.get(pluginId)?.value), label),
    [drafts, pluginId, label],
  );
  const save = useCallback(async () => drafts?.saveOne(pluginId), [drafts, pluginId]);
  return drafts && sharedState<T>(drafts.get(pluginId), setValue, save);
}

// The typed contract is a value, but outside the panel `setValue` is a
// `useState` setter, so an untyped page may pass an updater: honour it here too.
function nextValue(next: unknown, current: PluginValues | undefined): PluginValues {
  return (typeof next === "function" ? next(current) : next) as PluginValues;
}

// Load a plugin's settings into the panel's drafts; returns the cancel.
function loadDraft(drafts: PluginDrafts, pluginId: string, label: string, defaults: PluginValues): () => void {
  let cancelled = false;
  void api.plugins.settings
    .get(pluginId)
    .then((stored) => {
      if (!cancelled) drafts.adopt(pluginId, label, { ...defaults, ...(stored as PluginValues) });
    })
    .catch((e) => {
      // The defaults count as saved, so an untouched page whose load failed
      // is not written over its stored settings by the footer's Save.
      if (!cancelled) drafts.adopt(pluginId, label, { ...defaults }, apiErrorMessage(e, "Failed to load settings"));
    });
  return () => {
    cancelled = true;
  };
}

function sharedState<T>(
  draft: PluginDraft | undefined,
  setValue: (next: T) => void,
  save: () => Promise<void>,
): PluginSettingsState<T> {
  return {
    value: draft ? (draft.value as T) : null,
    setValue,
    save,
    saving: draft?.saving ?? false,
    error: draft?.error ?? null,
    dirty: draft ? isDraftDirty(draft) : false,
    sharedSave: true,
  };
}

// The page's own draft and Save, outside the Settings panel; idle when `pluginId` is null.
function useOwnDraft<T extends Record<string, unknown>>(
  pluginId: string | null,
  defaults: T,
): PluginSettingsState<T> {
  const [value, setValue] = useState<T | null>(null);
  const [saved, setSaved] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (pluginId === null) return;
    let cancelled = false;
    void api.plugins.settings
      .get(pluginId)
      .then((stored) => {
        if (cancelled) return;
        // Merge over defaults so a plugin can add a key without migrating
        // everyone's stored blob.
        const merged = { ...defaults, ...(stored as Partial<T>) } as T;
        setValue(merged);
        setSaved(JSON.stringify(merged));
      })
      .catch((e) => {
        if (cancelled) return;
        setValue({ ...defaults });
        setError(apiErrorMessage(e, "Failed to load settings"));
      });
    return () => {
      cancelled = true;
    };
    // `defaults` is a literal at the call site; re-running on its identity would
    // loop forever.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pluginId]);

  const save = useCallback(async () => {
    if (value === null || pluginId === null) return;
    setSaving(true);
    setError(null);
    try {
      await api.plugins.settings.put(pluginId, value);
      setSaved(JSON.stringify(value));
    } catch (e) {
      setError(apiErrorMessage(e, "Failed to save settings"));
    } finally {
      setSaving(false);
    }
  }, [pluginId, value]);

  return {
    value,
    setValue,
    save,
    saving,
    error,
    dirty: value !== null && JSON.stringify(value) !== saved,
    sharedSave: false,
  };
}
