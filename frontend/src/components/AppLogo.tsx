import type { ImgHTMLAttributes } from "react";
import { useInstanceLogo } from "../lib/useInstanceIdentity";

/** The Precursor logo, in the instance's colour when several instances exist (#588). */
export function AppLogo(props: Omit<ImgHTMLAttributes<HTMLImageElement>, "src">) {
  return <img src={useInstanceLogo()} {...props} />;
}
