import { afterEach, describe, expect, it, vi } from "vitest";

const sdkState = vi.hoisted(() => ({ startCallbacks: null as null | (() => void) }));

vi.mock("./api", () => ({
  api: { stt: { getToken: vi.fn(async () => ({ token: "t", endpoint: "https://x.test", language: "en-US" })) } },
}));

vi.mock("microsoft-cognitiveservices-speech-sdk", () => {
  class ConversationTranscriber {
    startTranscribingAsync(ok: () => void) {
      sdkState.startCallbacks = ok;
    }
    stopTranscribingAsync(ok: () => void) {
      ok();
    }
    close() {}
  }
  return {
    SpeechConfig: { fromEndpoint: () => ({}) },
    AudioConfig: { fromStreamInput: () => ({}) },
    ConversationTranscriber,
    ResultReason: { RecognizedSpeech: 1 },
    CancellationReason: { Error: 1 },
  };
});

import { AzureCaptureSession } from "./liveCaptureSession";

const track = { stop: vi.fn() };
vi.stubGlobal("navigator", {
  language: "en-US",
  mediaDevices: { getUserMedia: vi.fn(async () => ({ getTracks: () => [track] })) },
});

afterEach(() => {
  vi.useRealTimers();
});

describe("AzureCaptureSession", () => {
  it("arms no token refresh when stopped while the connection is pending", async () => {
    const setIntervalSpy = vi.spyOn(globalThis, "setInterval");
    const callbacks = { onFinal: vi.fn(), onInterim: vi.fn(), onReconnect: vi.fn(), onLost: vi.fn() };
    const session = new AzureCaptureSession({}, callbacks);
    const started = session.start();
    await vi.waitFor(() => expect(sdkState.startCallbacks).not.toBeNull());
    session.stop();
    sdkState.startCallbacks?.();
    await started;
    expect(setIntervalSpy).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalled();
  });
});
