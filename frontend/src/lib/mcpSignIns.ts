import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import type { MCPServerStatus } from "./types";

/** A user server whose sign-in another can use: what "same sign-in as" can name. */
export interface OAuthServerChoice {
  id: number;
  name: string;
}

type StatusFields = Pick<
  MCPServerStatus,
  "name" | "id" | "auth" | "auth_family" | "oauth_authorization_server" | "oauth_credential"
>;

/**
 * Whether another server may use ``s``'s sign-in: it signs in with OAuth with its
 * authorization server entered, and doesn't use another server's sign-in (the
 * backend's ``oauth_groups.can_be_followed``).
 */
function canBeFollowed(s: StatusFields): boolean {
  return s.auth === "oauth" && s.id != null && !!s.oauth_authorization_server && typeof s.oauth_credential !== "number";
}

/**
 * What the server list says about sign-ins: which servers share one (their
 * ``auth_family``, the backend's credential key) and the user servers that sign
 * in with OAuth.
 *
 * Servers in the same family share one token, one consent and one sign-in, so
 * one browser round-trip authenticates all of them: the Agent 365 endpoints,
 * and user servers sharing a sign-in. The SPA has to make the same distinction,
 * otherwise it prompts once per server, or collapses different credentials
 * into one slot. Until the list has loaded a server is its own family.
 */
class McpSignInStore extends VersionedStore {
  private families = new Map<string, string>();
  private choices: readonly OAuthServerChoice[] = [];

  /** Take in a server list (``GET /api/mcp/servers``). */
  learn(statuses: readonly StatusFields[]): void {
    for (const s of statuses) if (s.auth_family) this.families.set(s.name, s.auth_family);
    this.choices = statuses.filter(canBeFollowed).map((s) => ({ id: s.id as number, name: s.name }));
    this.notify();
  }

  /** Take in one server's family (an ``mcp.auth_required`` event). */
  learnOne(server: string, family: string | null | undefined): void {
    if (!family || this.families.get(server) === family) return;
    this.families.set(server, family);
    this.notify();
  }

  /** Whether ``server``'s family is known (listed, or named by an event). */
  knows(server: string): boolean {
    return this.families.has(server);
  }

  family(name: string): string {
    return this.families.get(name) ?? name;
  }

  oauthServers(): readonly OAuthServerChoice[] {
    return this.choices;
  }
}

export const mcpSignInStore = new McpSignInStore();

/** The sign-in ``name`` shares with other servers (its own name until known). */
export function mcpAuthFamily(name: string): string {
  return mcpSignInStore.family(name);
}

/** The user servers that sign in with OAuth, kept current by the server list. */
export function useOAuthServers(): readonly OAuthServerChoice[] {
  useStoreVersion(mcpSignInStore);
  return mcpSignInStore.oauthServers();
}

let loaded: Promise<void> | null = null;

/** Read the families once, at startup, before any sign-in prompt needs them. */
export function loadMcpSignIns(): Promise<void> {
  loaded ??= api.mcp
    .list(false)
    .then((list) => mcpSignInStore.learn(list))
    .catch(() => {
      loaded = null;
    });
  return loaded;
}
