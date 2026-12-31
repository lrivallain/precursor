import { useEffect, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import { api } from "../../lib/api";
import { useFlash } from "../../lib/useFlash";
import { KeyValueRows } from "./McpRowList";
import { Select, type SelectOption } from "../Select";
import { useOAuthServers } from "../../lib/mcpSignIns";
import {
  followsAnotherServer,
  registersClient,
  secretWillBeDropped,
  type McpServerForm,
} from "./mcpServerForm";

const INPUT = "w-full bg-surface border border-border rounded px-2 py-1.5 text-sm font-mono outline-none focus:border-accent";

type Update = (patch: Partial<McpServerForm>) => void;

/** The redirect URI to register with the provider, read once from the backend. */
function useRedirectUri(): string | null {
  const [uri, setUri] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.mcp
      .oauthRedirectUri()
      .then((r) => live && setUri(r.redirect_uri))
      .catch(() => live && setUri(null));
    return () => {
      live = false;
    };
  }, []);
  return uri;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <label className="block text-xs text-muted mb-1">{label}</label>
      {children}
    </div>
  );
}

function SecretField({ form, update }: { form: McpServerForm; update: Update }) {
  const dropped = secretWillBeDropped(form);
  const stored = form.oauthClientSecretSet && !form.oauthClearSecret && !dropped;
  return (
    <Field label="Client secret">
      <div className="flex gap-1">
        <input
          type="password"
          autoComplete="new-password"
          value={form.oauthClientSecret}
          onChange={(e) => update({ oauthClientSecret: e.target.value, oauthClearSecret: false })}
          placeholder={
            stored
              ? "Stored (leave empty to keep it)"
              : dropped
                ? "Enter it again: a new client or URL forgets the stored one"
                : "Optional: public clients have none"
          }
          className={INPUT}
        />
        {stored && (
          <button
            type="button"
            onClick={() => update({ oauthClientSecret: "", oauthClearSecret: true })}
            className="px-2 py-1.5 rounded border border-border text-xs text-muted hover:text-red-500 whitespace-nowrap"
          >
            Remove
          </button>
        )}
      </div>
    </Field>
  );
}

function RedirectUri() {
  const uri = useRedirectUri();
  const [copied, flash] = useFlash<boolean>(1500);
  if (!uri) return null;
  return (
    <Field label="Redirect URI to register with the provider">
      <div className="flex gap-1 items-center">
        <code className="flex-1 text-[11px] font-mono bg-surface border border-border rounded px-2 py-1 break-all select-all">
          {uri}
        </code>
        <button
          type="button"
          onClick={() => void navigator.clipboard.writeText(uri).then(() => flash(true))}
          data-tooltip="Copy the redirect URI"
          aria-label="Copy the redirect URI"
          className="p-1 rounded hover:bg-surface text-muted hover:text-text"
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
      </div>
    </Field>
  );
}

function ClientFields({ form, update }: { form: McpServerForm; update: Update }) {
  const registers = registersClient(form);
  return (
    <>
      <Field label="Client ID">
        <input
          type="text"
          value={form.oauthClientId}
          onChange={(e) => update({ oauthClientId: e.target.value })}
          placeholder="Optional: the client you registered with the provider"
          className={INPUT}
        />
        {registers && (
          <p className="text-[10px] text-muted mt-1">
            Without a client ID, the server registers Precursor itself at the first sign-in (dynamic
            client registration). Not every provider allows it: Google doesn&apos;t.
            {form.oauthClientSecretSet && " Saving without a client ID also removes the stored secret."}
          </p>
        )}
      </Field>
      {!registers && <SecretField form={form} update={update} />}
    </>
  );
}

/** The picker's value for a credential choice ("auto", "own" or a server id). */
function credentialValue(credential: McpServerForm["oauthCredential"]): string {
  return typeof credential === "number" ? `server:${credential}` : credential;
}

function parseCredential(value: string): McpServerForm["oauthCredential"] {
  if (value.startsWith("server:")) return Number(value.slice("server:".length));
  return value === "own" ? "own" : "auto";
}

/** Whose sign-in the server uses: automatic, its own, or another server's. */
function SignInChoice({ form, update }: { form: McpServerForm; update: Update }) {
  const others = useOAuthServers().filter((s) => s.id !== form.oauthServerId);
  const options: SelectOption[] = [
    { value: "auto", label: "Automatic" },
    { value: "own", label: "Its own sign-in" },
    ...others.map((s) => ({ value: `server:${s.id}`, label: `Same sign-in as ${s.name}` })),
  ];
  const hint = followsAnotherServer(form)
    ? "Signs in with that server's client, authorization server and tokens; the scopes below are added to its sign-in."
    : form.oauthCredential === "own"
      ? "Never shares its sign-in, even with a server with the same client."
      : "Servers with the same client ID and authorization server share one sign-in, with their scopes together.";
  return (
    <Field label="Sign-in">
      <Select
        value={credentialValue(form.oauthCredential)}
        onChange={(value) => update({ oauthCredential: parseCredential(value) })}
        options={options}
      />
      <p className="text-[10px] text-muted mt-1">{hint}</p>
    </Field>
  );
}

/** Client, scopes and extra parameters of a server that signs in with OAuth. */
export function OAuthFields({ form, update }: { form: McpServerForm; update: Update }) {
  const registers = registersClient(form);
  const follows = followsAnotherServer(form);
  return (
    <div className="space-y-2 border-l-2 border-border pl-2">
      <SignInChoice form={form} update={update} />
      {!follows && <ClientFields form={form} update={update} />}
      <Field label="Scopes">
        <input
          type="text"
          value={form.oauthScopes}
          onChange={(e) => update({ oauthScopes: e.target.value })}
          placeholder="Space-separated; empty asks for what the server advertises"
          className={INPUT}
        />
      </Field>
      {!follows && (
        <ProviderFields form={form} update={update} registers={registers} />
      )}
      <p className="text-[10px] text-muted">
        Save, then use Sign in on the server&apos;s card. Google only issues a refresh token with
        access_type=offline and prompt=consent among the extra parameters.
      </p>
    </div>
  );
}

function ProviderFields({ form, update, registers }: { form: McpServerForm; update: Update; registers: boolean }) {
  return (
    <>
      <KeyValueRows
        label="Extra authorization parameters"
        addLabel="+ Add parameter"
        rows={form.oauthParams}
        onChange={(oauthParams) => update({ oauthParams })}
        keyPlaceholder="access_type"
        removeLabel="Remove parameter"
      />
      <Field label="Authorization server">
        <input
          type="text"
          value={form.oauthAuthorizationServer}
          onChange={(e) => update({ oauthAuthorizationServer: e.target.value })}
          placeholder="Optional: pins the sign-in to this server"
          className={INPUT}
        />
      </Field>
      {!registers && <RedirectUri />}
    </>
  );
}
