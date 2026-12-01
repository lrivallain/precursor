import { createContext, useContext } from "react";
import type { RefObject } from "react";
import type { SectionPlugin } from "../../lib/plugins";
import type { PluginDescriptor } from "../../lib/types";

/**
 * What the app shell offers every workspace: its app-wide modals and the
 * app-wide state a workspace reads. The functions are stable.
 */
export interface ShellServices {
  openPalette: () => void;
  /** Open the settings, on `category` when given. */
  openSettings: (category?: string) => void;
  openArchive: () => void;
  /** `null` until the first fetch resolves. */
  pluginDescriptors: PluginDescriptor[] | null;
  enabledSections: SectionPlugin[];
  notificationsEnabledRef: RefObject<boolean>;
}

export const ShellContext = createContext<ShellServices | null>(null);

export function useShell(): ShellServices {
  const shell = useContext(ShellContext);
  if (!shell) throw new Error("useShell must be used within an AppShell");
  return shell;
}
