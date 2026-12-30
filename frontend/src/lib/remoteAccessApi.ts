// Remote access to the UI through a private tunnel (issue #521). Kept out of
// api.ts / types.ts, which are at their size limit. All but `context` are
// local-only: the backend answers 404 to a paired phone.
import { call } from "./apiClient";
import type * as Api from "./generated/apiTypes";

export type RemoteSession = Api.RemoteSessionRead;
export type PairingCode = Api.PairingCodeRead;
export type TunnelStatus = Api.TunnelStatusRead;
export type RemoteLink = Api.RemoteLinkRead;
export type SatellitePairing = Api.SatellitePairingRead;
export type SatelliteShares = Api.SatelliteSharesRead;

export const remoteApi = {
  access: () => call("GET /api/remote/access"),
  tunnel: () => call("GET /api/remote/tunnel"),
  setTunnel: (running: boolean, revokeSessions = false) =>
    call("PUT /api/remote/tunnel", { body: { running, revoke_sessions: revokeSessions } }),
  pairing: () => call("POST /api/remote/pairing"),
  // The tunnel's bare address, for a paired device that lost it.
  link: () => call("GET /api/remote/link"),
  rename: (id: string, label: string) =>
    call("PATCH /api/remote/sessions/{session_id}", { path: { session_id: id }, body: { label } }),
  revoke: (id: string) =>
    call("DELETE /api/remote/sessions/{session_id}", { path: { session_id: id } }),
  context: () => call("GET /api/remote/context"),
  // A pairing link for a satellite lending its tools (ADR-0003).
  satellitePairing: (name: string) => call("POST /api/remote/satellites/pairing", { body: { name } }),
  // What a satellite shares, read only: changed on the satellite (ADR-0003 §16).
  satelliteShares: (name: string) => call("GET /api/remote/satellites/{name}/shares", { path: { name } }),
};
