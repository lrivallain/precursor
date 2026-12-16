// The signed-in persona (`GET /api/me`), read once per window and shared by
// the persona menu and every user bubble's avatar. Read again when Settings
// switches the GitHub account or token; a failed read shows a guest and is
// retried, backing off, while someone reads the store.
import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { githubIdentityChanges } from "./githubAccounts";
import type { Me } from "./types";

const GUEST: Me = { github: null, github_token_source: "none", proxy_user: null };
const RETRY_MS = 5_000;
const MAX_RETRY_MS = 60_000;

export class MeStore extends VersionedStore {
  private me: Me | null = null;
  // The identity version the last successful read was for; -1 until one.
  private readFor = -1;
  // Bumped by every read, so only the latest one lands.
  private attempt = 0;
  private retryMs = RETRY_MS;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private stopWatching: (() => void) | null = null;

  constructor(private readonly fetchMe: () => Promise<Me> = () => api.me.get()) {
    super();
  }

  /** The persona, or null until the first read ends. */
  get(): Me | null {
    return this.me;
  }

  protected onActive(): void {
    this.stopWatching = githubIdentityChanges.subscribe(() => this.read());
    if (this.readFor !== githubIdentityChanges.getVersion()) this.read();
  }

  protected onIdle(): void {
    this.stopWatching?.();
    this.stopWatching = null;
    this.clearRetry();
    // A read still on its way lands nowhere and schedules no retry.
    this.attempt++;
  }

  private read(): void {
    this.clearRetry();
    const attempt = ++this.attempt;
    const version = githubIdentityChanges.getVersion();
    this.fetchMe().then(
      (me) => {
        if (attempt !== this.attempt) return;
        this.readFor = version;
        this.retryMs = RETRY_MS;
        this.land(me);
      },
      () => {
        if (attempt !== this.attempt) return;
        this.land(GUEST);
        this.retry = setTimeout(() => this.read(), this.retryMs);
        this.retryMs = Math.min(this.retryMs * 2, MAX_RETRY_MS);
      },
    );
  }

  private land(me: Me): void {
    this.me = me;
    this.notify();
  }

  private clearRetry(): void {
    if (this.retry !== null) clearTimeout(this.retry);
    this.retry = null;
  }
}

export const meStore = new MeStore();

/** The signed-in persona, or null while it loads. */
export function useMe(): Me | null {
  useStoreVersion(meStore);
  return meStore.get();
}

export interface Persona {
  /** The persona's name: GitHub name, login, the proxy's user, else "Guest". */
  label: string;
  avatarUrl: string | null;
  /** Initials to draw without a picture (a proxy-only sign-in). */
  initials: string | null;
  proxyUser: string | null;
}

/** How the persona is drawn (PersonaMenu, a user bubble's avatar). */
export function personaOf(me: Me | null): Persona {
  const github = me?.github ?? null;
  const proxyUser = me?.proxy_user ?? null;
  return {
    label: github?.name || github?.login || proxyUser || "Guest",
    avatarUrl: github?.avatar_url ?? null,
    // A proxy-only sign-in has no picture: its initials stand in.
    initials: github ? null : initialsOf(proxyUser),
    proxyUser,
  };
}

// "jane.doe@corp.com" → "JD"; "jdoe" → "JD" (two letters). Keeps the proxy persona
// recognisable without a photo.
export function initialsOf(name: string | null): string | null {
  if (!name) return null;
  const parts = name.split("@")[0].split(/[\s._-]+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? "").slice(0, 2);
  return letters ? letters.toUpperCase() : null;
}
