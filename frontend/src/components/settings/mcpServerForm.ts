import type {
  MCPAuthDetection,
  MCPServerAuth,
  MCPServerCreate,
  MCPServerStatus,
} from "../../lib/types";

export type McpTransport = "streamable_http" | "stdio";
export interface HeaderRow { key: string; value: string }

export interface McpServerForm {
  name: string;
  transport: McpTransport;
  url: string;
  command: string;
  args: string[];
  headers: HeaderRow[];
  auth: MCPServerAuth;
  authTenant: string;
  authResource: string;
  oauthClientId: string;
  /** Typed secret; empty keeps the stored one (the API never returns it). */
  oauthClientSecret: string;
  /** Whether a secret is stored for this server. */
  oauthClientSecretSet: boolean;
  /** Set to remove the stored secret (a public client). */
  oauthClearSecret: boolean;
  oauthScopes: string;
  oauthParams: HeaderRow[];
  oauthAuthorizationServer: string;
  /** What the stored secret belongs to (client, URL, authorization server); null when none. */
  oauthSecretFor: string | null;
  /** Whose sign-in it uses: automatic, its own, or another server's (its id). */
  oauthCredential: "auto" | "own" | number;
  /** The edited server's id (null for a new one): never offered as its own sign-in. */
  oauthServerId: number | null;
}

function oauthIdentity(clientId: string, url: string, authorizationServer: string): string {
  return [clientId.trim(), url.trim(), authorizationServer.trim()].join("\n");
}

/**
 * Whether saving drops the stored secret: the backend never sends one client's
 * secret to another, so a new client, URL or authorization server needs it again.
 */
export function secretWillBeDropped(form: McpServerForm): boolean {
  if (!form.oauthClientSecretSet || form.oauthClearSecret || form.oauthClientSecret) return false;
  const now = oauthIdentity(form.oauthClientId, form.url, form.oauthAuthorizationServer);
  return form.oauthSecretFor !== null && form.oauthSecretFor !== now;
}

/** Whether the provider registers a client for Precursor (no client ID entered). */
export function registersClient(form: Pick<McpServerForm, "oauthClientId">): boolean {
  return !form.oauthClientId.trim();
}

/** Whether it signs in as another server does ("same sign-in as"). */
export function followsAnotherServer(form: Pick<McpServerForm, "oauthCredential">): boolean {
  return typeof form.oauthCredential === "number";
}

/** Named rows as a record; rows without a name are dropped. */
export function rowsToRecord(rows: readonly HeaderRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    if (row.key.trim()) out[row.key.trim()] = row.value;
  }
  return out;
}

/** The OAuth sign-in fields of the payload; a secret is only sent when it changes. */
function oauthPayload(form: McpServerForm): Partial<MCPServerCreate> {
  if (form.auth !== "oauth") return {};
  // A registered client brings its own secret: none is sent without a client ID.
  const secret = form.oauthClearSecret || registersClient(form) ? "" : form.oauthClientSecret;
  return {
    oauth_client_id: form.oauthClientId.trim(),
    ...(secret || form.oauthClearSecret ? { oauth_client_secret: secret } : {}),
    oauth_scopes: form.oauthScopes.trim(),
    oauth_auth_params: rowsToRecord(form.oauthParams),
    oauth_authorization_server: form.oauthAuthorizationServer.trim(),
    oauth_credential: form.oauthCredential,
  };
}

/**
 * The create/update body for the editor's fields. Only the chosen transport's
 * fields are sent; header rows without a name are dropped.
 */
export function mcpServerPayload(form: McpServerForm): MCPServerCreate {
  const headers = rowsToRecord(form.headers);
  return {
    name: form.name.trim(),
    transport: form.transport,
    ...(form.transport === "streamable_http"
      ? {
          url: form.url.trim(),
          headers,
          auth: form.auth,
          // Sent even when empty so clearing the tenant falls back to the CLI default.
          auth_tenant: form.auth === "azure_cli" ? form.authTenant.trim() : null,
          auth_resource: form.auth === "azure_cli" ? form.authResource.trim() : null,
          ...oauthPayload(form),
        }
      : { command: form.command.trim(), args: form.args }),
  };
}

/** Replace the item at `index`. */
export function replaceAt<T>(items: readonly T[], index: number, next: T): T[] {
  return items.map((item, i) => (i === index ? next : item));
}

/** Drop the item at `index`. */
export function removeAt<T>(items: readonly T[], index: number): T[] {
  return items.filter((_, i) => i !== index);
}

type OAuthFormFields = Pick<
  McpServerForm,
  | "oauthClientId"
  | "oauthClientSecret"
  | "oauthClientSecretSet"
  | "oauthClearSecret"
  | "oauthScopes"
  | "oauthParams"
  | "oauthAuthorizationServer"
  | "oauthSecretFor"
  | "oauthCredential"
  | "oauthServerId"
>;

/** What a stored server's secret belongs to, or null when it has none. */
function storedSecretFor(server: MCPServerStatus | null): string | null {
  if (!server?.oauth_client_secret_set) return null;
  return oauthIdentity(server.oauth_client_id ?? "", server.url ?? "", server.oauth_authorization_server ?? "");
}

/** The OAuth sign-in fields of a stored server; the secret itself is never sent. */
function oauthFormFields(server: MCPServerStatus | null): OAuthFormFields {
  const params = server?.oauth_auth_params ?? {};
  return {
    oauthClientId: server?.oauth_client_id ?? "",
    oauthClientSecret: "",
    oauthClientSecretSet: server?.oauth_client_secret_set ?? false,
    oauthClearSecret: false,
    oauthScopes: server?.oauth_scopes ?? "",
    oauthParams: Object.entries(params).map(([key, value]) => ({ key, value })),
    oauthAuthorizationServer: server?.oauth_authorization_server ?? "",
    oauthSecretFor: storedSecretFor(server),
    oauthCredential: server?.oauth_credential ?? "auto",
    oauthServerId: server?.id ?? null,
  };
}

/** The editor's auth fields for a stored server (or defaults for a new one). */
export function authFormFields(
  server: MCPServerStatus | null,
): Pick<McpServerForm, "auth" | "authTenant" | "authResource"> & OAuthFormFields {
  return {
    auth: server?.auth ?? "none",
    authTenant: server?.auth_tenant ?? "",
    authResource: server?.auth_resource ?? "",
    ...oauthFormFields(server),
  };
}

/**
 * The form after an auth detection: an Entra server switches to Azure CLI
 * sign-in and fills the tenant and resource; anything else leaves it untouched,
 * so a detection never wipes values the user typed.
 */
export function applyAuthDetection(
  form: McpServerForm,
  detection: MCPAuthDetection,
): Partial<McpServerForm> {
  if (detection.auth !== "azure_cli") return {};
  return {
    auth: "azure_cli",
    authTenant: detection.tenant ?? form.authTenant,
    authResource: detection.resource ?? form.authResource,
  };
}

/** The `az login` that lets the Azure CLI mint a token for this server. */
export function azLoginCommand(tenant: string, resource: string): string {
  const where = tenant.trim() ? ` --tenant ${tenant.trim()}` : "";
  const scope = resource.trim().replace(/\/+$/, "") || "<resource>";
  return `az login${where} --scope ${scope}/.default`;
}
