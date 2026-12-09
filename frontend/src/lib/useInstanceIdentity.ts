import { useEffect } from "react";
import { api } from "./api";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { instanceIdentity, markedLogo, type InstanceIdentity } from "./instanceIdentity";

// Read once per window: the instance serving it never changes while it runs.
class InstanceIdentityStore extends VersionedStore {
  private identity: InstanceIdentity | null = null;
  private requested = false;

  get(): InstanceIdentity | null {
    return this.identity;
  }

  protected onActive(): void {
    if (this.requested) return;
    this.requested = true;
    api.system
      .getVersion()
      .then((info) => {
        this.identity = instanceIdentity(info);
        if (this.identity) this.notify();
      })
      .catch(() => {
        // Offline at load: the next reader asks again.
        this.requested = false;
      });
  }
}

export const instanceIdentityStore = new InstanceIdentityStore();

/** The instance to show in the UI, or null when there is only one. */
export function useInstanceIdentity(): InstanceIdentity | null {
  useStoreVersion(instanceIdentityStore);
  return instanceIdentityStore.get();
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
        // Every icon link, the PNG fallbacks included, or a browser preferring
        // one of those would show the unmarked logo.
        for (const link of document.querySelectorAll<HTMLLinkElement>('link[rel="icon"]')) {
          link.type = "image/svg+xml";
          link.removeAttribute("sizes");
          link.href = href;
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
