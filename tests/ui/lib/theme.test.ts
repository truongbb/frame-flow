import { afterEach, expect, it, vi } from "vitest";
import { applyTheme, initTheme, resolveTheme, useTheme } from "@/lib/theme";

function fakeMedia(dark: boolean) {
  const listeners: ((e: { matches: boolean }) => void)[] = [];
  const mql = { matches: dark, addEventListener: (_: string, l: (e: { matches: boolean }) => void) => listeners.push(l), removeEventListener: vi.fn() };
  vi.spyOn(window, "matchMedia").mockReturnValue(mql as never);
  return { flip(next: boolean) { mql.matches = next; listeners.forEach((l) => l({ matches: next })); }, mql };
}
afterEach(() => useTheme.setState({ choice: "system" }));

it.each([["system", false, "light"], ["system", true, "dark"], ["light", true, "light"], ["dark", false, "dark"]] as const)(
  "resolveTheme(%s, systemDark=%s) is %s", (choice, dark, out) => expect(resolveTheme(choice, dark)).toBe(out));

it("writes the resolved theme for system instead of removing the attribute", () => {
  fakeMedia(true);
  applyTheme("system");
  expect(document.documentElement.dataset.theme).toBe("dark");
});

it("follows the OS while the choice is system, and stops following after an explicit choice", () => {
  const media = fakeMedia(false);
  const stop = initTheme();
  expect(document.documentElement.dataset.theme).toBe("light");
  media.flip(true);
  expect(document.documentElement.dataset.theme).toBe("dark");
  useTheme.getState().setChoice("light");
  media.flip(true);
  expect(document.documentElement.dataset.theme).toBe("light");
  stop();
  expect(media.mql.removeEventListener).toHaveBeenCalled();
});
