import { Radio, Square } from "lucide-react";
import { useLiveCapture } from "../lib/liveCaptureStore";

/**
 * Shown while a live capture runs and its Live view is not on screen: the
 * recording keeps going in the background, and this is where to stop it.
 */
export function LiveCaptureBanner() {
  const capture = useLiveCapture();
  const { sessionId } = capture;
  if (sessionId === null || capture.isViewed(sessionId)) return null;
  const name = capture.title || "a live session";
  const error = capture.errorFor(sessionId);
  const unsaved = capture.unsavedFor(sessionId).length;
  return (
    <div
      role="status"
      className="flex items-center gap-2 px-3 py-2 border-b border-border bg-red-500/10 text-sm"
    >
      <Radio size={16} className="text-red-500 shrink-0 animate-pulse" aria-hidden />
      <span className="flex-1 min-w-0 truncate">
        <span className="font-medium">{capture.starting ? "Starting recording" : "Recording"}</span>
        <span className="text-muted"> · {name}</span>
        {error && <span className="text-red-500"> · {error}</span>}
      </span>
      {unsaved > 0 && (
        <button
          type="button"
          onClick={() => void capture.resend(sessionId)}
          disabled={capture.isResending(sessionId)}
          data-tooltip="Try saving the phrases that failed again"
          className="px-2 py-1 rounded border border-border text-xs disabled:opacity-50"
        >
          Resend {unsaved}
        </button>
      )}
      <button
        type="button"
        onClick={() => capture.stop()}
        data-tooltip="Stop the live recording"
        className="flex items-center gap-1 px-2 py-1 rounded bg-red-500 text-white text-xs"
      >
        <Square size={12} aria-hidden />
        Stop
      </button>
    </div>
  );
}
