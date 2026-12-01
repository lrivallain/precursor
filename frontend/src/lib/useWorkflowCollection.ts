import { useCallback, useEffect, useSyncExternalStore } from "react";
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

  useEffect(() => {
    void reload();
  }, [reload]);

  const workflows = store.list() ?? EMPTY;
  const error = store.error();
  const loading = store.list() === null && (store.loading() || error === null);

  const running = workflows.some((workflow) => workflow.status === "running");
  useEffect(() => {
    if (!enabled || !running) return;
    const timer = window.setInterval(() => store.refresh(), 2000);
    return () => window.clearInterval(timer);
  }, [enabled, running]);

  const upsert = useCallback((workflow: Workflow) => store.upsert(workflow), []);
  const remove = useCallback((id: number) => store.remove(id), []);

  return { workflows, loading, error, reload, upsert, remove };
}
