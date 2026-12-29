import { MonitorSmartphone, Play, Plus, Square, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import {
  closeMobileAccess,
  installCommands,
  SIGN_IN_COMMAND,
  tunnelScene,
  tunnelSummary,
  useMobileAccessOpen,
} from "../lib/mobileAccess";
import { useMobileAccess, type MobileAccess } from "../lib/useMobileAccess";
import { splitSessions } from "../lib/satellites";
import type { PairingCode } from "../lib/remoteAccessApi";
import { useConfirm } from "./ConfirmDialog";
import { CopyableLink } from "./CopyableLink";
import { MobileAccessDeviceLink } from "./MobileAccessDeviceLink";
import { MobileAccessDevices } from "./MobileAccessDevices";
import { MobileAccessSatellites } from "./MobileAccessSatellites";
import { Modal } from "./Modal";
import { SetupCommands } from "./SetupCommands";
import { TunnelAnimation } from "./TunnelAnimation";

/** Mounted once by the persona menu; shows the dialog while it is open. */
export function MobileAccessHost() {
  const open = useMobileAccessOpen();
  return open ? <MobileAccessModal onClose={closeMobileAccess} /> : null;
}

function MobileAccessModal({ onClose }: { onClose: () => void }) {
  const access = useMobileAccess();
  const { devices, satellites } = splitSessions(access.devices);
  const confirm = useConfirm();
  const state = access.tunnel?.state;
  // The paired device whose link is shown on top of this dialog, kept current
  // by the polling (gone once the device is signed out or the tunnel stops).
  const [linkForId, setLinkForId] = useState<string | null>(null);
  const linkFor = state === "active" ? (devices.find((d) => d.id === linkForId) ?? null) : null;
  const closeLink = useCallback(() => setLinkForId(null), [setLinkForId]);
  // Once hidden that way, it stays closed: a tunnel coming back must not
  // bring the popup back unasked.
  useEffect(() => {
    if (linkForId !== null && linkFor === null) closeLink();
  }, [closeLink, linkFor, linkForId]);

  async function stop() {
    const signOut =
      access.devices.length > 0 &&
      (await confirm({
        title: "Stop the tunnel",
        message:
          "Also sign out the paired devices? They will need a new QR code next time, and the OpenAI-compatible endpoint gets a new key.",
        confirmLabel: "Sign them out",
        cancelLabel: "Keep them paired",
      }));
    access.stop(signOut);
  }

  return (
    <>
      <Modal
        onClose={onClose}
        // Escape closes the device's link on top first, not both at once, and
        // nothing under it (Sign out...) can be reached while it is open.
        closeOnEscape={linkFor === null}
        inert={linkFor !== null}
        padded
        labelledBy="mobile-access-title"
        panelClassName="w-full max-w-md max-h-[85vh] overflow-y-auto rounded-2xl border border-border bg-surface p-5 shadow-xl"
      >
        <div className="flex items-center gap-2 mb-3">
          <MonitorSmartphone size={18} className="text-muted" />
          <h2 id="mobile-access-title" className="text-base font-semibold flex-1">
            Remote access
          </h2>
          <button type="button" onClick={onClose} aria-label="Close" data-tooltip="Close">
            <X size={16} />
          </button>
        </div>
        <TunnelAnimation scene={tunnelScene(state, devices.length)} />
        <p className="text-sm text-muted mb-3">{tunnelSummary(access.tunnel, devices.length)}</p>
        <Setup state={state} />
        {state === "active" && <PairingArea access={access} first={devices.length === 0} />}
        <MobileAccessDevices
          devices={devices}
          busy={access.busy}
          onRevoke={access.revoke}
          onRename={access.rename}
          onShowLink={state === "active" ? (d) => setLinkForId(d.id) : undefined}
          replacedAt={access.tunnel?.replaced_at}
        />
        <MobileAccessSatellites
          satellites={satellites}
          canAdd={state === "active"}
          busy={access.busy}
          onRevoke={access.revoke}
        />
        {access.error && <p className="text-sm text-red-500 mt-2">{access.error}</p>}
        <TunnelButton access={access} onStop={() => void stop()} />
      </Modal>
      {linkFor && <MobileAccessDeviceLink device={linkFor} onClose={closeLink} />}
    </>
  );
}

function Setup({ state }: { state: string | undefined }) {
  if (state === "missing_cli") return <SetupCommands commands={installCommands(navigator.userAgent)} />;
  if (state === "signed_out") return <SetupCommands commands={[SIGN_IN_COMMAND]} />;
  return null;
}

/** The QR code: on its own for the first device, then on "Add a device". */
function PairingArea({ access, first }: { access: MobileAccess; first: boolean }) {
  if (!first && !access.code) {
    return (
      <div className="flex justify-center mb-3">
        <button
          type="button"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50"
          disabled={access.busy}
          onClick={access.addDevice}
        >
          <Plus size={14} />
          Add a device
        </button>
      </div>
    );
  }
  return <Pairing code={access.code} onNewCode={access.newCode} onCancel={first ? undefined : access.cancelAdd} />;
}

function Pairing({ code, onNewCode, onCancel }: {
  code: PairingCode | null;
  onNewCode: () => void;
  onCancel?: () => void;
}) {
  if (!code?.qr_svg || !code.url) return <p className="text-sm text-muted mb-3">Preparing a code…</p>;
  const expires = new Date(code.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <div className="flex flex-col items-center gap-2 mb-3">
      <img
        src={`data:image/svg+xml;utf8,${encodeURIComponent(code.qr_svg)}`}
        alt="QR code to pair a device"
        className="w-48 h-48 rounded bg-white p-1"
      />
      <CopyableLink url={code.url} copyLabel="Copy the pairing link" testId="pairing-link" />
      <p className="text-xs text-muted text-center">
        Scan the code, or copy the link and open it on the device (a computer, a tablet without a
        camera). Works once, until {expires}. The device asks you to sign in with the Microsoft
        account that owns the tunnel, then opens Precursor.
      </p>
      <div className="flex gap-4">
        <button type="button" className="text-xs underline" onClick={onNewCode}>
          New code
        </button>
        {onCancel && (
          <button type="button" className="text-xs underline" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}


function TunnelButton({ access, onStop }: { access: MobileAccess; onStop: () => void }) {
  const state = access.tunnel?.state;
  if (state === undefined || state === "missing_cli") return null;
  const running = state === "active" || state === "starting";
  return (
    <div className="flex justify-end">
      <button
        type="button"
        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm border border-border bg-bg hover:bg-border disabled:opacity-50"
        disabled={access.busy}
        onClick={running ? onStop : access.start}
      >
        {running ? (
          <Square size={13} className="fill-current text-red-600 dark:text-red-400" />
        ) : (
          <Play size={13} className="fill-current text-green-600 dark:text-green-400" />
        )}
        {running ? "Stop the tunnel" : "Start the tunnel"}
      </button>
    </div>
  );
}
