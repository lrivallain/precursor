import type { ArgClause } from "./types";

const PATH_ARGS = ["path", "file_path", "filepath", "file", "filename", "dir", "directory", "folder"];

// A canvas write parks under "balanced" only when it aims at another conversation,
// so an "always allow" for it must stay tied to that conversation.
const CANVAS_WRITES = new Set(["write_canvas", "edit_canvas"]);

interface Call {
  server: string;
  raw_tool: string;
  arguments: string;
}

function parseArgs(raw: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(raw || "{}");
    return parsed !== null && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    // Unparseable arguments simply offer no condition.
    return null;
  }
}

/** The condition an "always allow" rule for this call starts with, or ``null`` for none. */
export function defaultClause(call: Call): ArgClause | null {
  const args = parseArgs(call.arguments);
  if (args === null) return null;
  if (call.server === "precursor" && CANVAS_WRITES.has(call.raw_tool)) {
    const id = args.conversation_id;
    // The gate compares ids lower-cased; the rule's ``equals`` doesn't.
    return typeof id === "string" && id.trim()
      ? { arg: "conversation_id", op: "equals", value: id.trim().toLowerCase() }
      : null;
  }
  for (const name of PATH_ARGS) {
    const v = args[name];
    if (typeof v !== "string" || !v.trim()) continue;
    // Inside the call's folder, or that exact path.
    const value = v.trim();
    const cut = value.replace(/\/+$/, "").lastIndexOf("/");
    if (cut > 0) return { arg: name, op: "under", value: value.slice(0, cut) };
    return { arg: name, op: "equals", value };
  }
  return null;
}
