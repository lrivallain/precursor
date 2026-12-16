import { describe, expect, it, vi } from "vitest";
import {
  SECTION_KIND,
  SECTION_SLOT,
  SETTINGS_PAGE_KIND,
  SETTINGS_PAGE_SLOT,
  getSection,
  getSettingsPage,
  quickActionChanges,
  registerOverlay,
  registerQuickAction,
  registerSection,
  registerSettingsPage,
  registeredSections,
  registeredSettingsPages,
  resolveOverlays,
  resolveQuickActions,
  resolveSections,
  resolveSettingsPages,
  sectionChanges,
  settingsPageChanges,
  updateSection,
  updateSettingsPage,
  type SectionPlugin,
} from "./plugins";
import type { PluginDescriptor } from "./types";

describe("plugin overlays", () => {
  it("shows only the overlays of enabled sections, in their order", () => {
    const A = () => null;
    registerOverlay({ id: "overlay-test-a", Component: A });
    registerOverlay({ id: "overlay-test-b", Component: A });
    expect(
      resolveOverlays(["overlay-test-b", "x", "overlay-test-a"]).map((o) => o.id),
    ).toEqual(["overlay-test-b", "overlay-test-a"]);
    expect(resolveOverlays([])).toEqual([]);
  });
});

describe("plugin quick actions", () => {
  const run = () => {};
  const icon = () => null;

  it("resolves the actions of enabled sections, in their order", () => {
    const offA = registerQuickAction({ id: "qa-test-a", label: "A", icon, run });
    const offB = registerQuickAction({ id: "qa-test-b", label: "B", icon, run });
    expect(resolveQuickActions(["qa-test-b", "x", "qa-test-a"]).map((a) => a.id)).toEqual([
      "qa-test-b",
      "qa-test-a",
    ]);
    offA();
    offB();
    expect(resolveQuickActions(["qa-test-a", "qa-test-b"])).toEqual([]);
  });

  it("tells the dock about each change, and an old unregister leaves a newer registration", () => {
    let changes = 0;
    const stop = quickActionChanges.subscribe(() => changes++);
    const off = registerQuickAction({ id: "qa-test-c", label: "Old", icon, run });
    const offNewer = registerQuickAction({ id: "qa-test-c", label: "New", icon, run });
    off();
    expect(resolveQuickActions(["qa-test-c"]).map((a) => a.label)).toEqual(["New"]);
    offNewer();
    expect(resolveQuickActions(["qa-test-c"])).toEqual([]);
    expect(changes).toBe(3);
    stop();
  });

  it("keeps a re-registration of the same action object when the first unregister runs", () => {
    const action = { id: "qa-test-d", label: "Same", icon, run };
    const first = registerQuickAction(action);
    const second = registerQuickAction(action);
    first();
    expect(resolveQuickActions(["qa-test-d"])).toEqual([action]);
    second();
    expect(resolveQuickActions(["qa-test-d"])).toEqual([]);
  });
});

describe("updating a section's labels", () => {
  const icon = () => null;
  const view = () => null;
  const section = (id: string, label: string): SectionPlugin => ({
    id,
    label,
    icon,
    description: "Blurb",
    openLabel: "Open",
    colors: {} as SectionPlugin["colors"],
    accent: { light: "#000", dark: "#fff" },
    Sidebar: view,
    Main: view,
  });
  const descriptor = (id: string, order = 1): PluginDescriptor => ({
    id,
    plugin_id: id,
    kind: SECTION_KIND,
    slot: SECTION_SLOT,
    config: { order },
    title: id,
    entry: null,
  });

  it("changes the labels it names, keeps the rest, and tells the readers", () => {
    registerSection(section("sec-test-a", "Jarvis"));
    const before = registeredSections();
    let changes = 0;
    const stop = sectionChanges.subscribe(() => changes++);
    updateSection("sec-test-a", { label: "Friday", newLabel: "New session", openLabel: undefined });
    stop();
    const updated = getSection("sec-test-a")!;
    expect(updated).toMatchObject({ label: "Friday", newLabel: "New session", openLabel: "Open", description: "Blurb" });
    expect(updated.Main).toBe(view);
    expect(changes).toBe(1);
    expect(registeredSections()).not.toBe(before);
    expect(resolveSections([descriptor("sec-test-a")]).map((s) => s.label)).toEqual(["Friday"]);
  });

  it("stays quiet when nothing changes", () => {
    registerSection(section("sec-test-b", "Same"));
    const before = registeredSections();
    let changes = 0;
    const stop = sectionChanges.subscribe(() => changes++);
    updateSection("sec-test-b", { label: "Same" });
    stop();
    expect(changes).toBe(0);
    expect(registeredSections()).toBe(before);
  });

  it("treats a repeat registration as a change", () => {
    registerSection(section("sec-test-c", "Old"));
    let changes = 0;
    const stop = sectionChanges.subscribe(() => changes++);
    registerSection(section("sec-test-c", "New"));
    stop();
    expect(changes).toBe(1);
    expect(getSection("sec-test-c")?.label).toBe("New");
  });

  it("ignores an unknown id with a warning", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    let changes = 0;
    const stop = sectionChanges.subscribe(() => changes++);
    updateSection("sec-test-missing", { label: "Nope" });
    stop();
    expect(changes).toBe(0);
    expect(getSection("sec-test-missing")).toBeUndefined();
    expect(warn).toHaveBeenCalledOnce();
    warn.mockRestore();
  });


  it("keeps the old name when given a blank one", () => {
    registerSection(section("sec-test-e", "Named"));
    updateSection("sec-test-e", { label: "  ", openLabel: "", description: "" });
    expect(getSection("sec-test-e")).toMatchObject({ label: "Named", openLabel: "Open", description: "" });
    registerSettingsPage({ id: "page-test-e", label: "Named", icon, Component: view });
    updateSettingsPage("page-test-e", { label: " " });
    expect(getSettingsPage("page-test-e")?.label).toBe("Named");
  });
  it("resolves against the registry it is given", () => {
    const registry = new Map([["sec-test-d", section("sec-test-d", "Given")]]);
    expect(resolveSections([descriptor("sec-test-d")], registry).map((s) => s.label)).toEqual(["Given"]);
  });
});

describe("updating a settings page's label", () => {
  const icon = () => null;
  const Component = () => null;
  const descriptor = (id: string): PluginDescriptor => ({
    id,
    plugin_id: id,
    kind: SETTINGS_PAGE_KIND,
    slot: SETTINGS_PAGE_SLOT,
    config: {},
    title: id,
    entry: null,
  });

  it("renames the page, keeps its component, and tells the tab list", () => {
    let changes = 0;
    const stop = settingsPageChanges.subscribe(() => changes++);
    registerSettingsPage({ id: "page-test-a", label: "Jarvis", icon, Component });
    updateSettingsPage("page-test-a", { label: "Friday" });
    updateSettingsPage("page-test-a", { label: "Friday" });
    stop();
    expect(changes).toBe(2);
    expect(getSettingsPage("page-test-a")).toMatchObject({ label: "Friday", Component });
    expect(resolveSettingsPages([descriptor("page-test-a")]).map((p) => p.label)).toEqual(["Friday"]);
    expect(resolveSettingsPages([descriptor("page-test-a")], registeredSettingsPages())).toHaveLength(1);
  });

  it("ignores an unknown id with a warning", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const before = registeredSettingsPages();
    updateSettingsPage("page-test-missing", { label: "Nope" });
    expect(registeredSettingsPages()).toBe(before);
    expect(warn).toHaveBeenCalledOnce();
    warn.mockRestore();
  });
});
