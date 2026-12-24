// Which named instance (#569) serves this window, and how the UI marks it: a
// title suffix, and the logo in its colour (favicon, in-app logos, a dot on
// the avatar). Shown when the registry has more than one instance, or when a
// lone `default` was given a name or a colour; otherwise a lone install looks
// as it always has.
import type * as Api from "./generated/apiTypes";

export interface InstanceIdentity {
  /** The name to show: `default`'s label when it has one. */
  name: string;
  color: string;
  /** Whether the logo takes `color`: `default` keeps the Precursor logo unless given a colour. */
  tinted: boolean;
}

type IdentityFields = Pick<
  Api.VersionInfo,
  "instance_name" | "instance_label" | "instance_color" | "instance_count"
>;

/** The sky between the logo's two gradient stops: the plain logo's colour. */
export const LOGO_COLOR = "#0ea5e9";

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
// For an instance added without --color: stable per name, so it never changes.
const PALETTE = ["#f97316", "#22c55e", "#a855f7", "#ec4899", "#14b8a6", "#ef4444"];
// The two stops of the logo's bubble gradient (public/logo.svg).
const LOGO_STOPS = [/(stop-color=")#38bdf8(")/i, /(stop-color=")#0284c7(")/i];

function paletteColor(name: string): string {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[hash % PALETTE.length];
}

/** Whether `color` is a `#rgb` / `#rrggbb` hex colour (instances.valid_color). */
export function isHexColor(color: string): boolean {
  return HEX.test(color);
}

/** The colour the app shows for an instance: its registry colour, else one derived from its name. */
export function instanceColor(name: string, color: string | null | undefined): string {
  return color && HEX.test(color) ? color : paletteColor(name);
}

/** Whether `default` was given a name or a colour: a lone one shows them too. */
function customisedDefault(name: string, label: string, coloured: boolean): boolean {
  return name === "default" && (label !== name || coloured);
}

export function instanceIdentity(info: Partial<IdentityFields> | null): InstanceIdentity | null {
  const name = info?.instance_name ?? "";
  if (!name) return null;
  const label = info?.instance_label || name;
  const coloured = isHexColor(info?.instance_color ?? "");
  if ((info?.instance_count ?? 1) <= 1 && !customisedDefault(name, label, coloured)) return null;
  const color = instanceColor(name, info?.instance_color);
  return { name: label, color, tinted: name !== "default" || coloured };
}

/**
 * The colour to tint the logo and the browser chrome with: none for the
 * `default` instance, which keeps the Precursor logo unless it was given a colour.
 */
export function logoTint(identity: InstanceIdentity | null): string | null {
  return identity?.tinted ? identity.color : null;
}

/** `title` with the instance's name last, e.g. `Chats · Precursor · work`. */
export function withInstance(title: string, identity: InstanceIdentity | null): string {
  return identity ? `${title} · ${identity.name}` : title;
}

/** `hex` mixed towards white (`amount` > 0) or black (`amount` < 0). */
export function shade(hex: string, amount: number): string {
  const full = hex.length === 4 ? `#${[...hex.slice(1)].map((c) => c + c).join("")}` : hex;
  const n = Number.parseInt(full.slice(1), 16);
  const mix = (c: number) =>
    Math.round(amount > 0 ? c + (255 - c) * amount : c * (1 + amount));
  return `#${[n >> 16, (n >> 8) & 255, n & 255]
    .map((c) => mix(c).toString(16).padStart(2, "0"))
    .join("")}`;
}

/**
 * The logo with its bubble in the instance's colour (the amber dot stays).
 * A logo without the expected gradient gets a dot in that colour instead.
 */
export function markedLogo(svg: string, color: string): string {
  if (!HEX.test(color)) return svg;
  if (LOGO_STOPS.every((stop) => stop.test(svg))) {
    return svg
      .replace(LOGO_STOPS[0], `$1${shade(color, 0.25)}$2`)
      .replace(LOGO_STOPS[1], `$1${shade(color, -0.25)}$2`);
  }
  return svg.replace(/<\/svg>\s*$/, `<circle cx="50" cy="50" r="12" fill="${color}"/></svg>`);
}
