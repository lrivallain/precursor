import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const settings = vi.hoisted(() => ({ value: { notifications_enabled: true } as Record<string, unknown> | null }));
const shown = vi.hoisted(() => ({ unfocused: [] as unknown[], now: [] as { onClick?: () => void }[] }));

vi.mock("./api", () => ({ api: {} }));
vi.mock("./settingsStore", () => ({ settingsStore: { current: () => settings.value } }));
vi.mock("./notifications", () => ({
  notifyIfUnfocused: (o: unknown) => shown.unfocused.push(o),
  notifyNow: (o: { onClick?: () => void }) => shown.now.push(o),
}));

import { createAppNotifier } from "./appNotifications";
import type { AgentSession, ReminderItem } from "./types";
import { workspaceRegistry, type WorkspaceHandle } from "./workspaceRegistry";

const agent = (id: number, unread: number, status = "idle") =>
  ({ id, title: `agent ${id}`, unread_count: unread, status }) as AgentSession;

let off: (() => void) | null = null;
const showAgent = vi.fn();

beforeEach(() => {
  settings.value = { notifications_enabled: true };
  shown.unfocused = [];
  shown.now = [];
  showAgent.mockReset();
  const handle = { selectedAgentId: () => 2, selectedTopicId: () => null, showAgent } as unknown as WorkspaceHandle;
  off = workspaceRegistry.register("ws", { current: handle });
});

afterEach(() => off?.());

describe("createAppNotifier", () => {
  it("notifies a new agent reply once, skipping the selected agent and the first load", () => {
    const notifier = createAppNotifier();
    notifier.agentsChanged([agent(1, 0), agent(2, 0)]);
    expect(shown.unfocused).toHaveLength(0);
    notifier.agentsChanged([agent(1, 1), agent(2, 1)]);
    expect(shown.unfocused).toEqual([expect.objectContaining({ title: "agent 1" })]);
  });

  it("opens the agent in the active workspace when its approval notification is clicked", () => {
    const notifier = createAppNotifier();
    notifier.agentsChanged([agent(3, 0)]);
    notifier.agentsChanged([agent(3, 0, "needs_approval")]);
    expect(shown.now).toHaveLength(1);
    shown.now[0].onClick?.();
    expect(showAgent).toHaveBeenCalledWith(3);
  });

  it("reads the setting when it would notify", () => {
    const notifier = createAppNotifier();
    settings.value = { notifications_enabled: false };
    notifier.remindersLoaded([{ id: 1, title: "r" } as ReminderItem]);
    expect(shown.unfocused).toHaveLength(0);
    settings.value = { notifications_enabled: true };
    notifier.remindersLoaded([{ id: 1, title: "r" } as ReminderItem, { id: 2, title: "s" } as ReminderItem]);
    expect(shown.unfocused).toEqual([expect.objectContaining({ title: "s" })]);
  });

  it("notifies each workflow transition once", () => {
    const notifier = createAppNotifier();
    notifier.busEvent({ type: "workflow.changed", workflow_id: 5, workflow_status: "completed", workflow_name: "W" });
    notifier.busEvent({ type: "workflow.changed", workflow_id: 5, workflow_status: "completed", workflow_name: "W" });
    expect(shown.unfocused).toHaveLength(1);
    notifier.busEvent({ type: "workflow.changed", workflow_id: 5, workflow_status: "awaiting_approval", workflow_name: "W" });
    expect(shown.now).toHaveLength(1);
  });
});
