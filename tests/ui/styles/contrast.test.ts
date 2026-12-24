import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/styles/index.css"), "utf8");
const [light, dark] = css.split(':root[data-theme="dark"]');
const tokens = (block: string) => Object.fromEntries([...block.matchAll(/--color-([\w-]+):\s*(#[0-9a-f]{6});/g)].map((m) => [m[1], m[2]]));
const palettes = { light: tokens(light), dark: { ...tokens(light), ...tokens(dark) } };

function luminance(hex: string) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** Text token on background token, as the shared components pair them. */
const PAIRS = [
  ["on-danger", "danger"], ["on-accent", "accent-solid"], ["on-accent", "accent-solid-hover"], ["accent-strong", "accent-tint"],
  ["muted", "bg"], ["muted", "surface"], ["muted", "surface-2"], ["muted", "surface-3"], ["muted", "accent-tint"],
  ["danger", "surface"], ["warn", "surface"], ["ok", "surface"],
] as const;

describe.each(["light", "dark"] as const)("%s theme", (theme) => {
  it.each(PAIRS)("%s on %s reads at WCAG AA", (text, background) => {
    const p = palettes[theme];
    expect(contrast(p[text], p[background])).toBeGreaterThanOrEqual(4.5);
  });
});
