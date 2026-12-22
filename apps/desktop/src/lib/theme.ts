import { create } from "zustand";

export type ThemeChoice = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";
const KEY = "frameflow.theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

function read(): ThemeChoice {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === "light" || saved === "dark" ? saved : "system";
  } catch {
    return "system";
  }
}

function systemIsDark(): boolean {
  return window.matchMedia?.(DARK_QUERY)?.matches ?? false;
}

export function resolveTheme(choice: ThemeChoice, systemDark: boolean): ResolvedTheme {
  if (choice === "system") return systemDark ? "dark" : "light";
  return choice;
}

/** Applies the choice to <html>, always as the resolved light/dark value so tokens never depend on the media query. */
export function applyTheme(choice: ThemeChoice, root: HTMLElement = document.documentElement): void {
  root.classList.add("theme-switching");
  root.dataset.theme = resolveTheme(choice, systemIsDark());
  requestAnimationFrame(() => root.classList.remove("theme-switching"));
}

interface ThemeState { choice: ThemeChoice; setChoice(choice: ThemeChoice): void }

export const useTheme = create<ThemeState>()((set) => ({
  choice: read(),
  setChoice: (choice) => {
    try { localStorage.setItem(KEY, choice); } catch { /* The choice still applies for this session. */ }
    applyTheme(choice);
    set({ choice });
  },
}));

/**
 * Call once before the first render so the saved theme paints without a flash.
 * While the choice is "system" it re-applies when the OS appearance changes; returns the unsubscribe.
 */
export function initTheme(): () => void {
  // Development screenshots can force a theme with ?theme=light|dark before the hash route.
  const forced = import.meta.env.DEV ? new URLSearchParams(location.search).get("theme") : null;
  if (forced === "light" || forced === "dark" || forced === "system") useTheme.setState({ choice: forced });
  applyTheme(useTheme.getState().choice);
  const media = window.matchMedia?.(DARK_QUERY);
  if (!media) return () => {};
  const onChange = () => { if (useTheme.getState().choice === "system") applyTheme("system"); };
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}
