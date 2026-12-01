import { api } from "./api";
import { BusListStore } from "./busListStore";
import type { BusEvent } from "./events";
import type { Workflow } from "./types";

/** Workflows, shared by the sidebar list and the overview / detail pane. */
const POLL_MS = 2000;

export class WorkflowListStore extends BusListStore<Workflow> {
  protected readonly fallbackError = "Could not load workflows.";
  private pollers = 0;
  private timer: ReturnType<typeof setInterval> | null = null;

  /**
   * Poll while a workflow runs, for as long as the returned stop is not
   * called. One timer serves every reader that asked.
   */
  startPolling(): () => void {
    if (this.pollers++ === 0) {
      this.timer = setInterval(() => {
        if (this.list()?.some((workflow) => workflow.status === "running")) this.poll();
      }, POLL_MS);
    }
    let stopped = false;
    return () => {
      if (stopped) return;
      stopped = true;
      if (--this.pollers === 0 && this.timer != null) {
        clearInterval(this.timer);
        this.timer = null;
      }
    };
  }

  protected fetchAll(): Promise<Workflow[]> {
    return api.workflows.list();
  }

  protected refetchOn(event: BusEvent): boolean {
    return event.type === "workflow.changed";
  }

  /** Insert or replace one workflow (an edit or run response). */
  upsert(workflow: Workflow): void {
    this.patch((prev) => {
      const list = prev ?? [];
      return list.some((item) => item.id === workflow.id)
        ? list.map((item) => (item.id === workflow.id ? workflow : item))
        : [workflow, ...list];
    });
  }

  remove(id: number): void {
    this.patch((prev) => (prev ?? []).filter((item) => item.id !== id));
  }
}

export const workflowListStore = new WorkflowListStore();
