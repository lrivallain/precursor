import { useCallback, useEffect, useSyncExternalStore } from "react";
import { useIsVisibleTab } from "./tabContext";
import { workflowListStore as store } from "./workflowListStore";
import type { Workflow } from "./types";

const EMPTY: Workflow[] = [];
const idle = () => () => {};

/**
 * The shared workflow list, read while `enabled` (the Workflows section is on
 * screen). Only then does it follow the event bus and poll running workflows.
 */
export function useWorkflowCollection(enabled: boolean) {
  useSyncExternalStore(enabled ? store.subscribe : idle, store.getSnapshot, store.getSnapshot);

  const reload = useCallback(async () => {
    if (!enabled) return;
    await store.load().catch(() => {});
  }, [enabled]);

  // Another reader may be loading the shared list already.
  useEffect(() => {
    if (enabled) void store.loadShared().catch(() => {});
  }, [enabled]);

  const workflows = store.list() ?? EMPTY;
  const error = store.error();
  const loading = store.list() === null && (store.loading() || error === null);

  // The store polls running workflows, one timer for every enabled reader on
  // screen: a hidden tab follows the bus only.
  const tabActive = useIsVisibleTab();
  useEffect(() => (enabled && tabActive ? store.startPolling() : undefined), [enabled, tabActive]);

  const upsert = useCallback((workflow: Workflow) => store.upsert(workflow), []);
  const remove = useCallback((id: number) => store.remove(id), []);

  return { workflows, loading, error, reload, upsert, remove };
}
