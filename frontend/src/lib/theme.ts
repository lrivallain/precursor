import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark" | "system";

const STORAGE_KEY = "precursor:theme";

function systemPrefersDark(): boolean {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

// The page background (--bg) per theme; an installed app paints its title bar
// with it, so it follows the theme chosen in Precursor, not only the OS one.
export const THEME_COLORS = { light: "#ffffff", dark: "#0b0d10" } as const;

// The colour of the instance serving this window (#588), which tints the
// browser chrome in place of the page background.
let instanceTint: string | null = null;

type ThemeColorMeta = { content: string; removeAttribute(name: string): void };

/** Point every theme-color meta at the active theme's colour, dropping the
 * per-scheme `media` that index.html uses until the app has loaded. */
export function syncThemeColor(
  metas: Iterable<ThemeColorMeta>,
  dark: boolean,
  tint: string | null = instanceTint,
): void {
  for (const meta of metas) {
    meta.removeAttribute("media");
    meta.content = tint ?? (dark ? THEME_COLORS.dark : THEME_COLORS.light);
  }
}

function syncThemeMetas(dark: boolean): void {
  syncThemeColor(document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]'), dark);
}

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  const dark = theme === "dark" || (theme === "system" && systemPrefersDark());
  root.classList.toggle("dark", dark);
  syncThemeMetas(dark);
}

/** Tint the browser chrome with the instance's colour (null: the theme's). */
export function setInstanceTint(tint: string | null): void {
  instanceTint = tint;
  syncThemeMetas(document.documentElement.classList.contains("dark"));
}

export function applyInitialTheme(): void {
  const stored = (localStorage.getItem(STORAGE_KEY) as Theme | null) ?? "system";
  applyTheme(stored);
}

export function setTheme(theme: Theme): void {
  localStorage.setItem(STORAGE_KEY, theme);
  applyTheme(theme);
}

export function getStoredTheme(): Theme {
  return (localStorage.getItem(STORAGE_KEY) as Theme | null) ?? "system";
}

function subscribeDark(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"],
  });
  return () => observer.disconnect();
}

function isDarkNow(): boolean {
  return document.documentElement.classList.contains("dark");
}

/** Whether dark mode is active, re-rendering whenever the theme flips. */
export function useIsDark(): boolean {
  return useSyncExternalStore(subscribeDark, isDarkNow);
}
