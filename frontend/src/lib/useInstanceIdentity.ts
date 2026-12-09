import { useEffect } from "react";
import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { instanceIdentity, markedLogo, type InstanceIdentity } from "./instanceIdentity";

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

/** Recolours the favicon's dot with the instance's colour. Once per window (AppShell). */
export function useInstanceFavicon(): void {
  const color = useInstanceIdentity()?.color;
  useEffect(() => {
    if (!color) return;
    let cancelled = false;
    fetch("/logo.svg")
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(String(r.status)))))
      .then((svg) => {
        if (cancelled) return;
        const href = `data:image/svg+xml,${encodeURIComponent(markedLogo(svg, color))}`;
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
      })
      .catch(() => {
        // Keep the plain logo: the title still names the instance.
      });
    return () => {
      cancelled = true;
    };
  }, [color]);
}
