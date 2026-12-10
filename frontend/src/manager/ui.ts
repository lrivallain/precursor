// The Manager's shared class names, so its buttons look alike everywhere.
const BASE =
  "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[13px] disabled:opacity-50 disabled:cursor-default";

export const BUTTON = `${BASE} border-border bg-bg text-text hover:bg-surface`;
export const PRIMARY = `${BASE} border-accent bg-accent text-white hover:opacity-90`;
export const DANGER = `${BASE} border-red-300 bg-bg text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950`;
export const DANGER_SOLID = `${BASE} border-red-600 bg-red-600 text-white hover:bg-red-700`;
export const ICON = "rounded px-1.5 py-0.5 text-muted hover:text-text disabled:opacity-40 disabled:cursor-default";
export const FIELD =
  "rounded-md border border-border bg-bg px-2 py-1 text-sm text-text outline-none focus:border-accent";
export const FIELD_BAD = "!border-red-500";
export const ERROR = "text-xs text-red-700 dark:text-red-400";
