import { create } from "zustand";

export type ThemeChoice = "system" | "light" | "dark";
const KEY = "frameflow.theme";

function read(): ThemeChoice {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === "light" || saved === "dark" ? saved : "system";
  } catch {
    return "system";
  }
}

/** Applies the choice to <html>; "system" removes the override so `prefers-color-scheme` decides. */
export function applyTheme(choice: ThemeChoice, root: HTMLElement = document.documentElement): void {
  root.classList.add("theme-switching");
  if (choice === "system") delete root.dataset.theme;
  else root.dataset.theme = choice;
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

/** Call once before the first render so the saved theme paints without a flash. */
export function initTheme(): void {
  // Development screenshots can force a theme with ?theme=light|dark before the hash route.
  const forced = import.meta.env.DEV ? new URLSearchParams(location.search).get("theme") : null;
  if (forced === "light" || forced === "dark" || forced === "system") useTheme.setState({ choice: forced });
  applyTheme(useTheme.getState().choice);
}
