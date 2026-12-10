// The Precursor logo tinted in an instance's colour, as data URLs. The plain
// SVG is fetched once and marked per colour, so a window can show several
// instances (the Manager lists them all) at the cost of one request.
import { useEffect } from "react";
import { VersionedStore, useStoreVersion } from "./externalStore";
import { markedLogo } from "./instanceIdentity";

export const LOGO = "/logo.svg";

export class InstanceLogoStore extends VersionedStore {
  private readonly hrefs = new Map<string, string>();
  private readonly pending = new Set<string>();
  private source: Promise<string> | null = null;

  constructor(private readonly url: string = LOGO) {
    super();
  }

  /** The logo in `color` as a data URL, or null until it is ready. */
  get(color: string): string | null {
    return this.hrefs.get(color) ?? null;
  }

  /** Start loading the logo in `color`, unless it is already there or on its way. */
  ensure(color: string): void {
    if (this.hrefs.has(color) || this.pending.has(color)) return;
    this.pending.add(color);
    this.svg()
      .then((svg) => {
        this.hrefs.set(color, `data:image/svg+xml,${encodeURIComponent(markedLogo(svg, color))}`);
        this.notify();
      })
      .catch(() => {
        // Keep the plain logo (the name still says which instance it is); the
        // next view asking for it tries again.
      })
      .finally(() => this.pending.delete(color));
  }

  private svg(): Promise<string> {
    this.source ??= fetch(this.url)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(String(r.status)))))
      .catch((error: unknown) => {
        this.source = null;
        throw error;
      });
    return this.source;
  }
}

export const instanceLogoStore = new InstanceLogoStore();

/** The logo in `color` (a data URL), or null for none or until it is ready. */
export function useTintedLogo(color: string | null, store: InstanceLogoStore = instanceLogoStore): string | null {
  useStoreVersion(store);
  useEffect(() => {
    if (color) store.ensure(color);
  }, [color, store]);
  return color ? store.get(color) : null;
}
