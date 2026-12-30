// An in-memory stand-in for pywebview's bridge, so the page can be tried in a
// plain browser (`manager.html?fake`). Never used in the Manager's window.
import { shortcutLabel } from "../lib/globalShortcut";
import type { InstanceRow, LogTail, ManagerBridge, QuickPromptInfo, Snapshot, UpdateSettingsInfo } from "./bridge";
import { nameProblem } from "./instanceForm";

const NAMED_COLORS = {
  sky: "#0ea5e9",
  cyan: "#06b6d4",
  teal: "#14b8a6",
  emerald: "#10b981",
  green: "#22c55e",
  orange: "#f97316",
  red: "#ef4444",
  rose: "#f43f5e",
  pink: "#ec4899",
  violet: "#8b5cf6",
  indigo: "#6366f1",
  slate: "#64748b",
};
const VERSION = "2026.12.1";
const HOME = "~/.precursor";
const DELAY_MS = 400;

function row(name: string, port: number, color: string, extra: Partial<InstanceRow> = {}): InstanceRow {
  const dir = name === "default" ? HOME : `${HOME}/instances/${name}`;
  return {
    name,
    label: name,
    is_default: name === "default",
    port,
    color,
    state: "stopped",
    error: null,
    running: false,
    url: null,
    version: "",
    data_dir: dir,
    env_file: `${dir}/.env`,
    log_file: `${dir}/logs/precursor.log`,
    login_item: false,
    deletable_data: name !== "default",
    role: "full",
    gateway: null,
    gateway_connected: null,
    ...extra,
  };
}

function running(r: InstanceRow): InstanceRow {
  return { ...r, state: "running", running: true, url: `http://127.0.0.1:${r.port}`, version: VERSION };
}

function stopped(r: InstanceRow): InstanceRow {
  return { ...r, state: r.state === "error" ? "error" : "stopped", running: false, url: null, version: "" };
}

const wait = () => new Promise((resolve) => setTimeout(resolve, DELAY_MS));

export function fakeBridge(): ManagerBridge {
  let rows: InstanceRow[] = [
    running(row("default", 9000, "", { login_item: true, label: "home" })),
    running(row("work", 9100, "#8b5cf6")),
    row("personal", 9001, "#22c55e"),
    row("lab", 9200, "", {
      state: "error",
      running: true,
      error: ".env line 3: PRECURSOR_PORT is not a number",
      log_file: null,
    }),
  ];

  const find = (name: string): InstanceRow => {
    const r = rows.find((x) => x.name === name);
    if (!r) throw new Error(`No instance named “${name}”.`);
    return r;
  };
  const update = (name: string, change: (r: InstanceRow) => InstanceRow) => {
    rows = rows.map((r) => (r.name === name ? change(r) : r));
  };
  const snapshot = (): Snapshot => {
    const ports = new Set(rows.map((r) => r.port));
    let port = Math.max(...ports) + 1;
    while (ports.has(port)) port++;
    return { instances: rows, named_colors: NAMED_COLORS, suggested_port: port, version: VERSION };
  };
  const stoppedOnly = (name: string, verb: string) => {
    const r = find(name);
    if (r.is_default) throw new Error(`“default” can’t be ${verb}.`);
    if (r.state === "running") throw new Error(`Stop “${name}” before it can be ${verb}.`);
  };
  const changed = async (fn: () => void): Promise<Snapshot> => {
    await wait();
    fn();
    return snapshot();
  };
  const sideEffect = async (name: string): Promise<null> => {
    find(name);
    return null;
  };

  let updates: UpdateSettingsInfo = { channel: "stable", checks_enabled: true, notifications_enabled: false };
  let quick: QuickPromptInfo = {
    enabled: true,
    shortcut: "alt+shift+space",
    label: "⌥⇧Space",
    state: "active",
    error: null,
    target: "",
    targets: ["default", "work"],
  };

  return {
    snapshot: async () => snapshot(),
    quick_prompt: async () => quick,
    manage_sharing: async () => null,
    set_quick_prompt: async (enabled, shortcut, target) => {
      await new Promise((r) => setTimeout(r, DELAY_MS));
      quick = { ...quick, enabled, shortcut, target, label: shortcutLabel(shortcut, true), state: enabled ? "active" : "off", error: null };
      return quick;
    },
    update_settings: async () => updates,
    set_update_settings: async (channel, checks_enabled, notifications_enabled) => {
      await new Promise((r) => setTimeout(r, DELAY_MS));
      updates = { channel, checks_enabled, notifications_enabled };
      return updates;
    },
    add: (name, port, color) =>
      changed(() => {
        const problem = nameProblem(name, rows.map((r) => r.name));
        if (problem) throw new Error(problem);
        rows = [...rows, row(name, port ?? snapshot().suggested_port, color)];
      }),
    rename: (old, name) =>
      changed(() => {
        if (old === "default") return update(old, (r) => ({ ...r, label: name }));
        stoppedOnly(old, "renamed");
        const problem = nameProblem(name, rows.map((r) => r.name), old);
        if (problem) throw new Error(problem);
        update(old, (r) => ({ ...row(name, r.port, r.color), login_item: r.login_item }));
      }),
    set_color: (name, color) => changed(() => update(name, (r) => ({ ...r, color }))),
    remove: (name) =>
      changed(() => {
        stoppedOnly(name, "removed");
        rows = rows.filter((r) => r.name !== name);
      }),
    start: (name) => changed(() => update(name, (r) => (r.state === "error" ? r : running(r)))),
    stop: (name) => changed(() => update(name, stopped)),
    restart: (name) => changed(() => update(name, running)),
    start_all: () => changed(() => (rows = rows.map((r) => (r.state === "stopped" ? running(r) : r)))),
    stop_all: () => changed(() => (rows = rows.map((r) => (r.running ? stopped(r) : r)))),
    set_login_item: (name, enabled) => changed(() => update(name, (r) => ({ ...r, login_item: enabled }))),
    open: sideEffect,
    reveal: sideEffect,
    open_log: sideEffect,
    edit_env: sideEffect,
    log_tail: async (name, lines): Promise<LogTail> => {
      const r = find(name);
      if (r.state !== "running") return { path: r.log_file, lines: r.log_file ? ["— stopped —"] : [] };
      const now = new Date().toISOString().slice(11, 19);
      const log = [
        `INFO  uvicorn running on ${r.url}`,
        "INFO  alembic upgrade head: up to date",
        "INFO  MCP: precursor tools ready (42)",
        `INFO  ${now} GET /api/version 200`,
      ];
      return { path: r.log_file, lines: log.slice(-lines) };
    },
  };
}
