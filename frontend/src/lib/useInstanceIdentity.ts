import { useEffect } from "react";
import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { instanceIdentity, logoTint, markedLogo, type InstanceIdentity } from "./instanceIdentity";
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

// The logo in the instance's colour, as a data URL: fetched once, shared by
// the favicon and every in-app logo.
class InstanceLogoStore extends VersionedStore {
  private href: string | null = null;
  private color: string | null = null;

  get(color: string): string | null {
    return color === this.color ? this.href : null;
  }

  /** Start loading the logo in `color`, unless it is already there or on its way. */
  ensure(color: string): void {
    if (color !== this.color) this.load(color);
  }

  private load(color: string): void {
    this.color = color;
    this.href = null;
    fetch(LOGO)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(String(r.status)))))
      .then((svg) => {
        if (this.color !== color) return;
        this.href = `data:image/svg+xml,${encodeURIComponent(markedLogo(svg, color))}`;
        this.notify();
      })
      .catch(() => {
        // Keep the plain logo (the title still names the instance); the next
        // view asking for it tries again.
        if (this.color === color) this.color = null;
      });
  }
}

const LOGO = "/logo.svg";
export const instanceLogoStore = new InstanceLogoStore();

/** The marked logo's data URL, or null with one instance (or until it is ready). */
function useMarkedLogo(): string | null {
  const color = logoTint(useInstanceIdentity());
  useStoreVersion(instanceLogoStore);
  useEffect(() => {
    if (color) instanceLogoStore.ensure(color);
  }, [color]);
  return color ? instanceLogoStore.get(color) : null;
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
