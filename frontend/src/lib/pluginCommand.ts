/**
 * The install command a user runs by hand, for this instance's installer.
 *
 * The backend sends the templates (`GET /api/plugins/environment`); this only
 * fills one in. On a `uv tool` install the generic template restates every
 * installed plugin, so a release of one of them gets that plugin's own
 * template, which leaves its installed release out.
 */
import type { PluginEnvironment } from "./types";

export type CommandTemplates = Pick<PluginEnvironment, "command_template" | "reinstall_templates">;

/** What to show before the environment is known. */
export const UV_PIP_COMMANDS: CommandTemplates = {
  command_template: "uv pip install <package>",
  reinstall_templates: {},
};

// A wheel URL ends in the standard `{name}-{version}-….whl` filename.
const WHEEL_URL = /\/([A-Za-z0-9._]+?)-\d[^/]*\.whl$/;
const DIST_NAME = /^[A-Za-z0-9._-]+/;

/**
 * The distribution a requirement installs, as the backend keys it
 * (`uv_receipt.canonical_name`): `Precursor_Jarvis @ https://…` and
 * `precursor-jarvis>=2` are both `precursor-jarvis`.
 */
export function canonicalName(value: string): string {
  const wheel = WHEEL_URL.exec(value);
  if (wheel) return normalize(wheel[1]);
  const head = value.includes(" @ ") ? value.split("@", 1)[0].trim() : value.trim();
  const name = DIST_NAME.exec(head);
  return name ? normalize(name[0]) : head.toLowerCase();
}

/** PEP 503: `precursor.jarvis` and `precursor__jarvis` are `precursor-jarvis`. */
function normalize(name: string): string {
  return name.replace(/[-_.]+/g, "-").toLowerCase();
}

/**
 * `template` with its `<package>` placeholder replaced by `requirement`, quoted
 * for a POSIX shell. Requirements are anything but shell-safe: `pkg>=1.2`
 * pasted bare is a redirect that writes a file called `=1.2`, and
 * `pkg @ https://…` is three arguments.
 */
export function installCommand(template: string, requirement: string): string {
  const safe = requirement === "<package>" || /^[A-Za-z0-9._\-/:+,@]+$/.test(requirement);
  const quoted = safe ? requirement : `'${requirement.replace(/'/g, `'\\''`)}'`;
  return template.replace("<package>", quoted);
}

/** The command installing `requirement` here, naming each plugin once. */
export function pluginCommand(templates: CommandTemplates, requirement: string): string {
  const byName = templates.reinstall_templates;
  const name = canonicalName(requirement);
  // Own keys only: a typed `constructor` must not find `Object`.
  const own = Object.hasOwn(byName, name) ? byName[name] : templates.command_template;
  return installCommand(own, requirement);
}
