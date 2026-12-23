import { Check, Copy } from "lucide-react";
import { useFlash } from "../lib/useFlash";

/** A link as selectable text with a copy button: for a device that can't scan a QR code. */
export function CopyableLink({ url, copyLabel, testId }: { url: string; copyLabel: string; testId?: string }) {
  const [copied, flash] = useFlash<boolean>(1500);
  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      flash(true);
    } catch {
      // Clipboard unavailable (insecure context, permission): the link stays selectable.
    }
  }
  return (
    <div className="flex w-full items-center gap-2 rounded border border-border bg-bg px-2 py-1.5">
      <code className="min-w-0 flex-1 select-all truncate font-mono text-xs" data-testid={testId}>
        {url}
      </code>
      <button
        type="button"
        className="shrink-0 rounded p-1 text-muted hover:bg-surface hover:text-text"
        aria-label={copyLabel}
        data-tooltip={copied ? "Copied!" : "Copy the link"}
        onClick={() => void copy()}
      >
        {copied ? <Check size={14} className="text-green-500" /> : <Copy size={14} />}
      </button>
    </div>
  );
}
