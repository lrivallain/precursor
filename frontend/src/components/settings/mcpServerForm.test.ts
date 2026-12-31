import { describe, expect, it } from "vitest";
import type { MCPServerStatus } from "../../lib/types";
import {
  applyAuthDetection,
  authFormFields,
  azLoginCommand,
  secretWillBeDropped,
  followsAnotherServer,
  mcpServerPayload,
  registersClient,
  removeAt,
  replaceAt,
  type McpServerForm,
} from "./mcpServerForm";

const form: McpServerForm = {
  name: " my-server ",
  transport: "streamable_http",
  url: " https://example.com/mcp ",
  command: "npx",
  args: ["-y", "pkg"],
  headers: [{ key: " Authorization ", value: "Bearer x" }, { key: "  ", value: "dropped" }],
  auth: "none",
  authTenant: "",
  authResource: "",
  oauthClientId: "",
  oauthClientSecret: "",
  oauthClientSecretSet: false,
  oauthClearSecret: false,
  oauthScopes: "",
  oauthParams: [],
  oauthAuthorizationServer: "",
  oauthSecretFor: null,
  oauthCredential: "auto",
  oauthServerId: null,
};

const oauthForm: McpServerForm = {
  ...form,
  auth: "oauth",
  oauthClientId: " id.apps ",
  oauthScopes: " gmail.readonly openid ",
  oauthParams: [{ key: " access_type ", value: "offline" }, { key: " ", value: "dropped" }],
  oauthAuthorizationServer: " https://accounts.example.com ",
};

describe("mcpServerPayload", () => {
  it("sends the URL and named headers for HTTP", () => {
    expect(mcpServerPayload(form)).toEqual({
      name: "my-server",
      transport: "streamable_http",
      url: "https://example.com/mcp",
      headers: { Authorization: "Bearer x" },
      auth: "none",
      auth_tenant: null,
      auth_resource: null,
    });
  });

  it("sends the trimmed tenant and resource for Azure CLI sign-in", () => {
    const payload = mcpServerPayload({
      ...form,
      auth: "azure_cli",
      authTenant: " contoso.onmicrosoft.com ",
      authResource: " api://abc ",
    });
    expect(payload).toMatchObject({
      auth: "azure_cli",
      auth_tenant: "contoso.onmicrosoft.com",
      auth_resource: "api://abc",
    });
  });

  it("sends the OAuth client, scopes and named parameters, without a secret to keep", () => {
    expect(mcpServerPayload(oauthForm)).toMatchObject({
      auth: "oauth",
      oauth_client_id: "id.apps",
      oauth_scopes: "gmail.readonly openid",
      oauth_auth_params: { access_type: "offline" },
      oauth_authorization_server: "https://accounts.example.com",
    });
    expect(mcpServerPayload(oauthForm)).not.toHaveProperty("oauth_client_secret");
  });

  it("sends no secret when the provider registers the client", () => {
    const registering = { ...oauthForm, oauthClientId: "  ", oauthClientSecret: "typed" };
    expect(registersClient(registering)).toBe(true);
    expect(registersClient(oauthForm)).toBe(false);
    const payload = mcpServerPayload(registering);
    expect(payload).toMatchObject({ auth: "oauth", oauth_client_id: "" });
    expect(payload).not.toHaveProperty("oauth_client_secret");
  });

  it("sends whose sign-in the server uses", () => {
    expect(mcpServerPayload(oauthForm)).toMatchObject({ oauth_credential: "auto" });
    const following = { ...oauthForm, oauthCredential: 7 as const };
    expect(followsAnotherServer(following)).toBe(true);
    expect(followsAnotherServer(oauthForm)).toBe(false);
    expect(mcpServerPayload(following)).toMatchObject({ oauth_credential: 7 });
  });

  it("sends a typed secret, and an empty one to remove the stored secret", () => {
    expect(mcpServerPayload({ ...oauthForm, oauthClientSecret: "s3" })).toMatchObject({
      oauth_client_secret: "s3",
    });
    expect(mcpServerPayload({ ...oauthForm, oauthClearSecret: true })).toMatchObject({
      oauth_client_secret: "",
    });
  });

  it("leaves the OAuth fields out for another auth mode", () => {
    expect(mcpServerPayload({ ...oauthForm, auth: "none" })).not.toHaveProperty("oauth_client_id");
  });

  it("sends the command and arguments for stdio", () => {
    expect(mcpServerPayload({ ...form, transport: "stdio", command: " npx " })).toEqual({
      name: "my-server",
      transport: "stdio",
      command: "npx",
      args: ["-y", "pkg"],
    });
  });
});

describe("row helpers", () => {
  it("replace and remove by index", () => {
    expect(replaceAt(["a", "b", "c"], 1, "x")).toEqual(["a", "x", "c"]);
    expect(removeAt(["a", "b", "c"], 0)).toEqual(["b", "c"]);
  });
});

describe("applyAuthDetection", () => {
  const detected = { auth_required: true, message: "" } as const;

  it("switches to Azure CLI and fills the detected tenant and resource", () => {
    expect(
      applyAuthDetection(form, { ...detected, auth: "azure_cli", tenant: "t1", resource: "api://r" }),
    ).toEqual({ auth: "azure_cli", authTenant: "t1", authResource: "api://r" });
  });

  it("keeps typed values the server did not advertise", () => {
    const typed = { ...form, authResource: "api://typed" };
    expect(
      applyAuthDetection(typed, { ...detected, auth: "azure_cli", tenant: "", resource: null }),
    ).toEqual({ auth: "azure_cli", authTenant: "", authResource: "api://typed" });
  });

  it("changes nothing for a non-Entra server", () => {
    expect(applyAuthDetection(form, { ...detected, auth: "none", tenant: null, resource: null })).toEqual({});
  });
});

describe("azLoginCommand", () => {
  it("names the tenant and the resource's default scope", () => {
    expect(azLoginCommand(" t1 ", "api://r/")).toBe("az login --tenant t1 --scope api://r/.default");
    expect(azLoginCommand("", "")).toBe("az login --scope <resource>/.default");
  });
});

describe("authFormFields", () => {
  it("loads a stored OAuth server without its secret", () => {
    const fields = authFormFields({
      auth: "oauth",
      auth_tenant: null,
      auth_resource: null,
      oauth_client_id: "id.apps",
      oauth_client_secret_set: true,
      oauth_scopes: "openid",
      oauth_auth_params: { access_type: "offline", prompt: "consent" },
      oauth_authorization_server: null,
      oauth_credential: 3,
    } as unknown as MCPServerStatus);
    expect(fields).toMatchObject({
      auth: "oauth",
      oauthClientId: "id.apps",
      oauthClientSecret: "",
      oauthClientSecretSet: true,
      oauthClearSecret: false,
      oauthScopes: "openid",
      oauthAuthorizationServer: "",
      oauthCredential: 3,
    });
    expect(fields.oauthParams).toEqual([
      { key: "access_type", value: "offline" },
      { key: "prompt", value: "consent" },
    ]);
  });

  it("defaults a new server to no sign-in", () => {
    expect(authFormFields(null)).toMatchObject({ auth: "none", oauthParams: [], oauthClientSecretSet: false });
  });
});

describe("secretWillBeDropped", () => {
  const stored = {
    ...form,
    auth: "oauth" as const,
    url: "https://gmailmcp.example/mcp/v1",
    oauthClientId: "id.apps",
    oauthClientSecretSet: true,
    oauthSecretFor: "id.apps\nhttps://gmailmcp.example/mcp/v1\n",
  };

  it("keeps the secret while the client, URL and authorization server stay", () => {
    expect(secretWillBeDropped(stored)).toBe(false);
  });

  it("warns when the URL or the client changes and no secret is typed", () => {
    expect(secretWillBeDropped({ ...stored, url: "https://gmailmcp.example/mcp/v1self" })).toBe(true);
    expect(secretWillBeDropped({ ...stored, oauthClientId: "other" })).toBe(true);
  });

  it("says nothing once a new secret is typed, or the secret is removed anyway", () => {
    expect(secretWillBeDropped({ ...stored, oauthClientId: "other", oauthClientSecret: "s" })).toBe(false);
    expect(secretWillBeDropped({ ...stored, oauthClientId: "other", oauthClearSecret: true })).toBe(false);
  });
});
