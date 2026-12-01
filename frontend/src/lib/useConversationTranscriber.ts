import { useCallback, useEffect, useRef } from "react";
import type { MeetingSegment } from "./types";
import { liveCaptureStore, useLiveCapture } from "./liveCaptureStore";

/** An audio input device offered in the capture picker. */
export interface AudioInputDevice {
  deviceId: string;
  label: string;
}

interface Options {
  /** The live session whose recording this view shows and drives. */
  sessionId: number;
  /** Whether Azure STT is configured server-side (gates capture). */
  enabled: boolean;
  /** BCP-47 language tag, e.g. "en-US" / "fr-FR". */
  lang?: string;
  /** Selected input deviceId (e.g. a virtual loopback). Undefined = default. */
  deviceId?: string;
  /** Also capture the default microphone and mix it with the selected device. */
  captureMic?: boolean;
  /** Session title, shown by the recording indicator outside the view. */
  title?: string;
  /** Highest recording run already in the transcript (see `StartCapture`). */
  lastRun: () => number;
  /** Called with each phrase the capture saved to this session's transcript. */
  onSegment: (segment: MeetingSegment) => void;
  /**
   * Called after a transparent reconnect (an Azure ~20-min 1006 drop), not on
   * the first connect: Azure re-numbers speakers on each new session.
   */
  onReconnect?: () => void;
  /** An unsaved phrase (negative `localId`) was resent and saved. */
  onResolved?: (localId: number, segment: MeetingSegment) => void;
}

interface Result {
  supported: boolean;
  /** This session is being recorded. */
  listening: boolean;
  /** start() was called and the session is not live yet (token, SDK, devices). */
  starting: boolean;
  /** The current interim (in-progress) phrase of this session's recording. */
  interim: string;
  error: string | null;
  /** Phrases of this session whose write failed. */
  unsaved: number;
  /** Try once more to save them (a no-op while a resend runs). */
  resend: () => void;
  resending: boolean;
  start: () => void;
  stop: () => void;
}

async function enumerateAudioInputs(): Promise<MediaDeviceInfo[]> {
  if (!navigator.mediaDevices?.enumerateDevices) return [];
  const devices = await navigator.mediaDevices.enumerateDevices();
  return devices.filter((d) => d.kind === "audioinput");
}

/**
 * Enumerate audio input devices for the capture picker.
 *
 * Browsers withhold device labels (and real ids) until the page has microphone
 * access. With a persistent grant — any browser that has recorded here before —
 * plain enumeration already returns them. Otherwise `probe` opens and
 * immediately releases a throwaway stream to unlock them. Only pass it from a
 * user gesture: even a momentary capture lights the browser's recording
 * indicator (which replaces the tab favicon), so it must never run just because
 * a session was opened.
 */
export async function listAudioInputDevices({
  probe = false,
}: { probe?: boolean } = {}): Promise<AudioInputDevice[]> {
  let inputs = await enumerateAudioInputs();
  if (probe && (inputs.length === 0 || inputs.some((d) => !d.label))) {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      for (const track of stream.getTracks()) track.stop();
    } catch {
      // Permission denied / no device — keep what we have (labels may be blank).
    }
    inputs = await enumerateAudioInputs();
  }
  return (
    inputs
      // Before access is granted, browsers return an id-less placeholder that
      // can't be selected and would just duplicate "Default input".
      .filter((d) => d.deviceId)
      .map((d, i) => ({
        deviceId: d.deviceId,
        label: d.label || `Microphone ${i + 1}`,
      }))
  );
}

/**
 * The Live view's handle on the app-wide live capture (`liveCaptureStore`).
 *
 * The capture itself lives in the store, so unmounting or hiding the view
 * leaves the recording running; this hook only reads its state for one
 * session and forwards the segments saved while the view is mounted.
 * Changing language mid-session takes a stop()/start() cycle (the caller
 * orchestrates it): Azure can't switch the recognizer's language in place.
 */
export function useConversationTranscriber({
  sessionId,
  title,
  enabled,
  lang,
  deviceId,
  captureMic,
  lastRun,
  onSegment,
  onReconnect,
  onResolved,
}: Options): Result {
  const capture = useLiveCapture();
  const mine = capture.isCapturing(sessionId);

  const onSegmentRef = useRef(onSegment);
  const onReconnectRef = useRef(onReconnect);
  const onResolvedRef = useRef(onResolved);
  onSegmentRef.current = onSegment;
  onReconnectRef.current = onReconnect;
  onResolvedRef.current = onResolved;
  useEffect(
    () =>
      liveCaptureStore.onEvent((event) => {
        if (event.sessionId !== sessionId) return;
        if (event.type === "segment") onSegmentRef.current(event.segment);
        else if (event.type === "resolved") onResolvedRef.current?.(event.localId, event.segment);
        else onReconnectRef.current?.();
      }),
    [sessionId],
  );

  useEffect(() => liveCaptureStore.view(sessionId), [sessionId]);

  const settingsRef = useRef({ title, lang, deviceId, captureMic, lastRun });
  settingsRef.current = { title, lang, deviceId, captureMic, lastRun };
  const start = useCallback(() => {
    if (!enabled) return;
    const { lastRun: run, ...settings } = settingsRef.current;
    liveCaptureStore.start({ sessionId, lastRun: run(), ...settings });
  }, [enabled, sessionId]);
  const stop = useCallback(() => {
    liveCaptureStore.stopSessions([sessionId]);
  }, [sessionId]);

  return {
    supported: enabled,
    listening: mine && capture.listening,
    starting: mine && capture.starting,
    interim: mine ? capture.interim : "",
    error: capture.errorFor(sessionId),
    unsaved: capture.unsavedFor(sessionId).length,
    resend: () => void liveCaptureStore.resend(sessionId),
    resending: capture.isResending(sessionId),
    start,
    stop,
  };
}
