import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach } from "vitest";
import { cleanup } from "@testing-library/react";
import { setActiveLocale } from "@/i18n";

// jsdom has no matchMedia; report a light OS with inert listeners.
if (typeof window.matchMedia === "undefined") {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (media: string) => ({
      matches: false,
      media,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

// The default test locale is en, so existing English assertions keep passing.
beforeEach(() => setActiveLocale("en"));

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.removeAttribute("lang");
});

/** Overrides getBoundingClientRect on one element so pointer math has a real box in jsdom. */
export function stubRect(el: Element, r: { left: number; top: number; width: number; height: number }): void {
  const rect = { ...r, x: r.left, y: r.top, right: r.left + r.width, bottom: r.top + r.height, toJSON: () => r };
  Object.defineProperty(el, "getBoundingClientRect", { configurable: true, value: () => rect });
}
