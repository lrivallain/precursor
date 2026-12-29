import { describe, expect, it } from "vitest";
import { canonicalName, installCommand, pluginCommand } from "./pluginCommand";

const OLD = "https://example.invalid/v2026.12.3/precursor_jarvis-2026.12.3-py3-none-any.whl";
const NEW = "https://example.invalid/v2026.12.4/precursor_jarvis-2026.12.4-py3-none-any.whl";

describe("canonicalName", () => {
  it("names what a requirement installs, as the backend keys it", () => {
    expect(canonicalName(`Precursor_Jarvis @ ${NEW}`)).toBe("precursor-jarvis");
    expect(canonicalName("precursor-kanban>=2.0")).toBe("precursor-kanban");
    expect(canonicalName("precursor-ai[tray]")).toBe("precursor-ai");
    expect(canonicalName(NEW)).toBe("precursor-jarvis");
    expect(canonicalName("  precursor-notes ")).toBe("precursor-notes");
    expect(canonicalName("precursor.jarvis==2")).toBe("precursor-jarvis");
    expect(canonicalName("precursor__jarvis==2")).toBe("precursor-jarvis");
  });
});

describe("installCommand", () => {
  it("quotes a requirement a shell would split or redirect", () => {
    expect(installCommand("uv pip install <package>", "pkg>=1.2")).toBe("uv pip install 'pkg>=1.2'");
    expect(installCommand("uv pip install <package>", "pkg")).toBe("uv pip install pkg");
  });
});

describe("pluginCommand", () => {
  // #712: the generic uv tool template restates every installed plugin.
  const templates = {
    command_template: `uv tool install --force precursor-ai --with 'precursor-jarvis @ ${OLD}' --with <package>`,
    reinstall_templates: { "precursor-jarvis": "uv tool install --force precursor-ai --with <package>" },
  };

  it("names an installed plugin once, at the release asked for", () => {
    const command = pluginCommand(templates, `precursor-jarvis @ ${NEW}`);
    expect(command).toBe(`uv tool install --force precursor-ai --with 'precursor-jarvis @ ${NEW}'`);
    expect(command).not.toContain(OLD);
  });

  it("ignores names an object inherits", () => {
    expect(pluginCommand(templates, "constructor")).toContain("--with constructor");
  });

  it("keeps every installed plugin for a new one", () => {
    expect(pluginCommand(templates, "precursor-kanban")).toBe(
      `uv tool install --force precursor-ai --with 'precursor-jarvis @ ${OLD}' --with precursor-kanban`,
    );
  });
});
