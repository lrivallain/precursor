import type * as Api from "./generated/apiTypes";

export interface MCPTool {
  name: string;
  description: string;
}

export interface MCPServerStatus {
  name: string;
  transport: string;
  command: string | null;
  command_bin: string | null;
  args: string[];
  url: string | null;
  state:
    | "disconnected"
    | "connecting"
    | "connected"
    | "ready"
    | "error"
    | "needs_auth"
    | "disabled";
  error: string | null;
  tools: MCPTool[];
  // True when ``tools`` was restored from Precursor's persisted catalogue rather
  // than listed by a live session, so the list is shown but the server is not
  // claimed to be connected.
  tools_from_cache: boolean;
  builtin: boolean;
  enabled: boolean;
  // Workiq-only: hosted HTTP + OAuth (writes) when true, local stdio when false.
  // null for servers where preview mode does not apply.
  preview: boolean | null;
  // True when this server signs in through Precursor's browser OAuth flow, so
  // the UI offers the sign-in / re-authenticate action.
  oauth: boolean;
  // Populated for user-defined entries only.
  id: number | null;
  header_keys: string[];
  // How a user-defined HTTP server signs in; "none" for built-ins.
  auth: MCPServerAuth;
  auth_tenant: string | null;
  auth_resource: string | null;
  // "oauth" only (else null/empty): the client the user registered, whether a
  // secret is stored (never the secret itself), the scopes, the extra
  // authorization parameters and the authorization server it is pinned to.
  oauth_client_id: string | null;
  oauth_client_secret_set: boolean;
  oauth_scopes: string | null;
  oauth_auth_params: Record<string, string>;
  oauth_authorization_server: string | null;
  // Whose sign-in it uses: "auto" (shared with the servers with the same client
  // and authorization server), "own", or another server's id.
  oauth_credential: "auto" | "own" | number;
  // OAuth servers only: the sign-in it shares with others (servers with the same
  // value sign in once between them); null for the rest.
  auth_family: string | null;
}

/**
 * ``GET /api/mcp/auth/diagnostics`` — everything the backend knows about the
 * WorkIQ OAuth credentials, in one extractable blob.
 *
 * Deliberately loose about ``credentials``/``events`` payloads: this is a
 * diagnostic surface read by humans (via ``window.precursorWorkiqAuthReport()``)
 * rather than a contract the UI renders, so it should keep working when the
 * backend adds a field rather than needing a mirrored edit here.
 */
export interface McpAuthDiagnostics {
  generated_at: string;
  settings: Record<string, unknown>;
  credentials: Record<string, unknown>[];
  events: Record<string, unknown>[];
}

// The editor narrows ``transport`` to the two values the backend accepts.
export type MCPServerCreate = Api.UserServerCreate & { transport: "streamable_http" | "stdio" };
export type MCPServerUpdate = Api.UserServerUpdate;
export type MCPServerAuth = Api.MCPAuthDetection["auth"];
export type MCPAuthDetection = Api.MCPAuthDetection;
