import { LOGO, useTintedLogo } from "../lib/instanceLogoStore";
import type { InstanceRow } from "./bridge";
import { logoColor } from "./instanceState";

/** The logo in the instance's colour; `default` keeps the Precursor one. */
export function InstanceLogo({
  row,
  size,
}: {
  row: Pick<InstanceRow, "name" | "color" | "is_default">;
  size: number;
}) {
  const href = useTintedLogo(logoColor(row)) ?? LOGO;
  return <img src={href} width={size} height={size} alt="" aria-hidden="true" className="shrink-0" />;
}
