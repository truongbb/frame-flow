import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(() => { cleanup(); localStorage.clear(); });

/** Overrides getBoundingClientRect on one element so pointer math has a real box in jsdom. */
export function stubRect(el: Element, r: { left: number; top: number; width: number; height: number }): void {
  const rect = { ...r, x: r.left, y: r.top, right: r.left + r.width, bottom: r.top + r.height, toJSON: () => r };
  Object.defineProperty(el, "getBoundingClientRect", { configurable: true, value: () => rect });
}
