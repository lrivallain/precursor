import { Check, Copy } from "lucide-react";
import type { SetupCommand } from "../lib/mobileAccess";
import { useFlash } from "../lib/useFlash";

/** Commands to run: a short label in the UI font, the command in mono, a copy button. */
export function SetupCommands({ commands }: { commands: SetupCommand[] }) {
  const [copied, flash] = useFlash<string>(1500);
  async function copy(command: string) {
    try {
      await navigator.clipboard.writeText(command);
      flash(command);
    } catch {
      // Clipboard unavailable (insecure context, permission): the command stays selectable.
    }
  }
  return (
    <ul className="mb-3 divide-y divide-border rounded border border-border bg-bg">
      {commands.map(({ os, command }) => (
        <li key={os} className="flex items-center gap-2 px-2 py-1.5">
          <span className="w-16 shrink-0 text-xs text-muted">{os}</span>
          <code className="min-w-0 flex-1 select-all break-all font-mono text-xs">{command}</code>
          <button
            type="button"
            className="shrink-0 rounded p-1 text-muted hover:bg-surface hover:text-text"
            aria-label={`Copy the ${os} command`}
            data-tooltip={copied === command ? "Copied!" : "Copy"}
            onClick={() => void copy(command)}
          >
            {copied === command ? <Check size={14} className="text-green-500" /> : <Copy size={14} />}
          </button>
        </li>
      ))}
    </ul>
  );
}
