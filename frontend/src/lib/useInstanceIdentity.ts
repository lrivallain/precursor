import { useEffect } from "react";
import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { LOGO_COLOR, instanceIdentity, logoTint, type InstanceIdentity } from "./instanceIdentity";
import { LOGO, useTintedLogo } from "./instanceLogoStore";
import { setInstanceTint } from "./theme";

const RETRY_MS = 5_000;
const MAX_RETRY_MS = 60_000;

// Read once per window: the instance serving it never changes while it runs
// (an instance added meanwhile shows after a reload). A failed read is retried,
// backing off, since the readers stay subscribed for the window's whole life.
export class InstanceIdentityStore extends VersionedStore {
  private identity: InstanceIdentity | null = null;
  private requested = false;
  private retryMs = RETRY_MS;
  private retry: ReturnType<typeof setTimeout> | null = null;

  get(): InstanceIdentity | null {
    return this.identity;
  }

  protected onActive(): void {
    if (!this.requested) this.request();
  }

  protected onIdle(): void {
    if (this.retry === null) return;
    clearTimeout(this.retry);
    this.retry = null;
    this.requested = false;
  }

  private request(): void {
    this.requested = true;
    this.retry = null;
    api.system
      .getVersion()
      .then((info) => {
        this.identity = instanceIdentity(info);
        if (this.identity) this.notify();
      })
      .catch(() => {
        this.retry = setTimeout(() => this.request(), this.retryMs);
        this.retryMs = Math.min(this.retryMs * 2, MAX_RETRY_MS);
      });
  }
}

export const instanceIdentityStore = new InstanceIdentityStore();

/** The instance to show in the UI, or null when there is only one. */
export function useInstanceIdentity(): InstanceIdentity | null {
  useStoreVersion(instanceIdentityStore);
  return instanceIdentityStore.get();
}

/** The marked logo's data URL, or null with one instance (or until it is ready). */
function useMarkedLogo(): string | null {
  return useTintedLogo(logoTint(useInstanceIdentity()));
}

/** The assistant's colour in a conversation: the logo's, so the instance's when it is tinted. */
export function useAssistantColor(): string {
  return logoTint(useInstanceIdentity()) ?? LOGO_COLOR;
}

/** The logo to show in the app: in the instance's colour when there are several. */
export function useInstanceLogo(): string {
  return useMarkedLogo() ?? LOGO;
}

/** The SVG at `href` drawn as a PNG of `sizes` ("32x32"), or `href` if it can't be. */
function pngOf(href: string, sizes: string): Promise<string> {
  const side = Number.parseInt(sizes, 10) || 32;
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = side;
      const ctx = canvas.getContext("2d");
      if (!ctx) return resolve(href);
      ctx.drawImage(img, 0, 0, side, side);
      resolve(canvas.toDataURL("image/png"));
    };
    img.onerror = () => resolve(href);
    img.src = href;
  });
}

/**
 * Marks the window as the instance's: the favicon in its colour, and the
 * browser chrome tinted with it (`theme-color`). Once per window (AppShell).
 */
export function useInstanceFavicon(): void {
  const href = useMarkedLogo();
  const color = logoTint(useInstanceIdentity());
  useEffect(() => {
    if (!href) return;
    let cancelled = false;
    for (const link of document.querySelectorAll<HTMLLinkElement>('link[rel="icon"]')) {
      if (link.type === "image/svg+xml") {
        link.href = href;
        continue;
      }
      // The PNG fallbacks stay PNG, for browsers without SVG favicons; a
      // browser preferring one of them would otherwise show the plain logo.
      void pngOf(href, link.sizes.toString()).then((png) => {
        if (!cancelled) link.href = png;
      });
    }
    return () => {
      cancelled = true;
    };
  }, [href]);
  useEffect(() => {
    // Kept by theme.ts, so a theme change (Settings) keeps the tint.
    setInstanceTint(color);
    return () => setInstanceTint(null);
  }, [color]);
}
