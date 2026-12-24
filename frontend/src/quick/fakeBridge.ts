// An in-memory stand-in for pywebview's bridge, so the page can be tried in a
// plain browser (`quick.html?fake`). Never used in the quick prompt's window.
import type { InstanceContext, QuickBridge, QuickInstance } from "./bridge";

const DELAY_MS = 600;
const INSTANCES: QuickInstance[] = [
  { name: "default", label: "home", is_default: true, color: "", state: "running" },
  { name: "work", label: "work", is_default: false, color: "#f59e0b", state: "running" },
  { name: "lab", label: "lab", is_default: false, color: "#8b5cf6", state: "stopped" },
];
const TOPICS = ["Release 2026.12", "Precursor roadmap", "Customer escalations", "Reading list"];

const wait = () => new Promise((r) => setTimeout(r, DELAY_MS));

export function fakeBridge(): QuickBridge {
  return {
    snapshot: async () => ({ instances: INSTANCES, instance: "default", mode: "chat", shortcut: "⌥⇧Space", platform: "darwin" }),
    context: async (name): Promise<InstanceContext> => ({
      running: true,
      agents_enabled: name !== "default",
      topics: TOPICS.map((title, i) => ({ id: i + 1, title })),
    }),
    send: async (name, mode, prompt) => {
      await wait();
      if (prompt.includes("fail")) throw new Error(`SendError: ${name} refused the prompt.`);
      return { kind: mode, title: prompt.slice(0, 60), url: `http://127.0.0.1:8000/${mode}s/1`, instance: name };
    },
    hide: async () => null,
    fit: async () => null,
  };
}
