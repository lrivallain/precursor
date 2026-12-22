import { QrCode, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Z_INDEX } from "../lib/constants";
import { lastSeenLabel } from "../lib/mobileAccess";
import { remoteApi, type RemoteLink, type RemoteSession } from "../lib/remoteAccessApi";
import { useBusyAction } from "../lib/useBusyAction";
import { CopyableLink } from "./CopyableLink";
import { Modal } from "./Modal";

/**
 * The tunnel's address for one paired device that lost it (a closed tab, a
 * forgotten bookmark). The device is still signed in, so the bare address
 * gets it back in: no new pairing code.
 */
export function MobileAccessDeviceLink({ device, onClose }: { device: RemoteSession; onClose: () => void }) {
  const [link, setLink] = useState<RemoteLink | null>(null);
  const { error, run } = useBusyAction();
  useEffect(() => {
    let cancelled = false;
    void run(async () => {
      const fresh = await remoteApi.link();
      if (!cancelled) setLink(fresh);
    });
    return () => {
      cancelled = true;
    };
  }, [run]);

  const paired = new Date(device.created_at).toLocaleDateString();
  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      manageFocus
      padded
      zIndex={Z_INDEX.MODAL_NESTED}
      labelledBy="device-link-title"
      panelClassName="w-full max-w-sm max-h-[85vh] overflow-y-auto rounded-2xl border border-border bg-surface p-5 shadow-xl"
    >
      <div className="flex items-center gap-2 mb-3">
        <QrCode size={18} className="text-muted" />
        <h2 id="device-link-title" className="min-w-0 flex-1 truncate text-base font-semibold">
          {device.label}
        </h2>
        <button type="button" onClick={onClose} aria-label="Close" data-tooltip="Close">
          <X size={16} />
        </button>
      </div>
      <p className="text-xs text-muted mb-3">
        Paired on {paired} · {lastSeenLabel(device.last_used_at)}
      </p>
      {link ? (
        <div className="flex flex-col items-center gap-2">
          <img
            src={`data:image/svg+xml;utf8,${encodeURIComponent(link.qr_svg)}`}
            alt={`QR code to open Precursor on ${device.label}`}
            className="w-48 h-48 rounded bg-white p-1"
          />
          <CopyableLink url={link.url} copyLabel="Copy the link" testId="device-link" />
          <p className="text-xs text-muted text-center">
            Scan the code, or open the link, on this device. It is still paired, so Precursor
            opens after the tunnel's Microsoft sign-in. If it asks to pair again (its browser data
            was cleared), sign it out and add it as a new device.
          </p>
        </div>
      ) : error ? (
        <p className="text-sm text-red-500">{error}</p>
      ) : (
        <p className="text-sm text-muted">Getting the link…</p>
      )}
    </Modal>
  );
}
