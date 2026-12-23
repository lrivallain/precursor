import { Pencil, QrCode, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { lastSeenLabel, pairedOnOldAddress } from "../lib/mobileAccess";
import type { RemoteSession } from "../lib/remoteAccessApi";

interface Props {
  devices: RemoteSession[];
  busy: boolean;
  onRevoke: (id: string) => void;
  onRename: (id: string, label: string) => void;
  /** Show a device's link again (it lost it); unset while the tunnel is down, which hides the button. */
  onShowLink?: (device: RemoteSession) => void;
  /** When the tunnel was replaced by a new one, with a new address. */
  replacedAt?: string | null;
}

/**
 * The paired mobile devices: when each was last seen, its link again (QR
 * button), rename (pencil, or double-click the name), or sign out.
 */
export function MobileAccessDevices({ devices, busy, onRevoke, onRename, onShowLink, replacedAt }: Props) {
  if (devices.length === 0) return null;
  const anyOld = devices.some((d) => pairedOnOldAddress(d.created_at, replacedAt));
  return (
    <div className="mb-3">
      <h3 className="text-xs uppercase tracking-wide text-muted mb-1">Paired devices</h3>
      <ul className="text-sm divide-y divide-border">
        {devices.map((d) => {
          // Its session belongs to the old address: the new link opens unpaired.
          const old = pairedOnOldAddress(d.created_at, replacedAt);
          return (
            <li key={d.id} className="flex items-center gap-2 py-1">
              <DeviceName device={d} busy={busy} onRename={(label) => onRename(d.id, label)} />
              {old && <OldAddress />}
              <span
                className="shrink-0 text-xs text-muted"
                data-tooltip={`Last seen ${new Date(d.last_used_at).toLocaleString()}\nPaired ${new Date(d.created_at).toLocaleDateString()}`}
              >
                {lastSeenLabel(d.last_used_at)}
              </span>
              {onShowLink && !old && (
                <button
                  type="button"
                  className="shrink-0 rounded p-1 text-muted hover:bg-surface hover:text-text"
                  aria-label={`Show the link for ${d.label}`}
                  data-tooltip="Show its link (QR code)"
                  onClick={() => onShowLink(d)}
                >
                  <QrCode size={13} />
                </button>
              )}
              <button type="button" className="text-xs underline" disabled={busy} onClick={() => onRevoke(d.id)}>
                Sign out
              </button>
            </li>
          );
        })}
      </ul>
      {anyOld && replacedAt && (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
          The tunnel got a new address on {new Date(replacedAt).toLocaleDateString()}. On a device marked
          Old address, the home-screen icon or bookmark still opens the old one: sign it out, then add it
          again.
        </p>
      )}
    </div>
  );
}

/** The tunnel got a new address after this device was paired; the steps are under the list. */
function OldAddress() {
  return (
    <span className="inline-flex shrink-0 items-center gap-1 text-xs text-amber-600 dark:text-amber-400">
      <TriangleAlert size={12} aria-hidden />
      Old address
    </span>
  );
}

function DeviceName({ device, busy, onRename }: {
  device: RemoteSession;
  busy: boolean;
  onRename: (label: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  if (draft === null) {
    return (
      <>
        <span
          className="flex-1 min-w-0 truncate cursor-text"
          data-tooltip={`${device.label}\nDouble-click to rename`}
          // One change at a time: no new rename while another is being saved.
          onDoubleClick={() => !busy && setDraft(device.label)}
        >
          {device.label}
        </span>
        {/* The keyboard and screen-reader way in (double-click is a shortcut). */}
        <button
          type="button"
          className="shrink-0 rounded p-1 text-muted hover:bg-surface hover:text-text"
          aria-label={`Rename ${device.label}`}
          data-tooltip="Rename"
          disabled={busy}
          onClick={() => setDraft(device.label)}
        >
          <Pencil size={13} />
        </button>
      </>
    );
  }
  const save = () => {
    const label = draft.trim();
    if (label && label !== device.label) onRename(label);
    setDraft(null);
  };
  return (
    <input
      // Focus the field the user just double-clicked into.
      // oxlint-disable-next-line jsx-a11y/no-autofocus
      autoFocus
      aria-label="Device name"
      maxLength={120}
      className="flex-1 min-w-0 rounded border border-accent bg-bg px-1 text-sm"
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onFocus={(e) => e.currentTarget.select()}
      onBlur={save}
      onKeyDown={(e) => {
        // Enter also confirms an IME candidate (Chinese, Japanese, Korean...).
        if (e.key === "Enter" && !e.nativeEvent.isComposing) save();
        if (e.key === "Escape") {
          e.stopPropagation(); // keep the dialog open
          // Escape also dismisses IME candidates: only cancel once composing ends.
          if (!e.nativeEvent.isComposing) setDraft(null);
        }
      }}
    />
  );
}
