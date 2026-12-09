// Which named instance (#569) serves this window, and how the UI marks it: a
// title suffix and a coloured dot. Shown only when the registry has more than
// one instance; a lone install looks as it always has.
import type * as Api from "./generated/apiTypes";

export interface InstanceIdentity {
  name: string;
  color: string;
}

type IdentityFields = Pick<Api.VersionInfo, "instance_name" | "instance_color" | "instance_count">;

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
// For an instance added without --color: stable per name, so it never changes.
const PALETTE = ["#f97316", "#22c55e", "#a855f7", "#ec4899", "#14b8a6", "#ef4444"];
// The logo's own accent dot (public/logo.svg), recoloured to mark the instance.
const LOGO_DOT = /(<circle cx="46" cy="18" r="6" fill=")#[0-9a-f]+(")/i;

function paletteColor(name: string): string {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[hash % PALETTE.length];
}

export function instanceIdentity(info: Partial<IdentityFields> | null): InstanceIdentity | null {
  const name = info?.instance_name ?? "";
  if (!name || (info?.instance_count ?? 1) <= 1) return null;
  const color = info?.instance_color ?? "";
  return { name, color: HEX.test(color) ? color : paletteColor(name) };
}

/** `title` with the instance's name last, e.g. `Chats · Precursor · work`. */
export function withInstance(title: string, identity: InstanceIdentity | null): string {
  return identity ? `${title} · ${identity.name}` : title;
}

/** The logo with its dot in the instance's colour (one is added if the logo has none). */
export function markedLogo(svg: string, color: string): string {
  if (!HEX.test(color)) return svg;
  if (LOGO_DOT.test(svg)) return svg.replace(LOGO_DOT, `$1${color}$2`);
  return svg.replace(/<\/svg>\s*$/, `<circle cx="50" cy="50" r="12" fill="${color}"/></svg>`);
}
