import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// Colour tokens from src/styles/index.css (`--color-<name>`), so that e.g.
// `text-muted` and `text-text-strong` classify as colours, never font sizes.
const COLOR_TOKENS = [
  "bg", "surface", "surface-2", "surface-3",
  "border", "border-strong",
  "text-strong", "text", "text-body", "muted-strong", "muted", "faint",
  "accent", "accent-strong", "accent-solid", "accent-solid-hover",
  "accent-tint", "accent-tint-strong", "accent-border", "on-accent",
  ...["ok", "danger", "warn", "info"].flatMap((s) => [s, `${s}-bg`, `${s}-border`]),
  "media",
];

// The custom scales (contract): type scale, radii, shadows. Control heights
// h-7/h-8/h-9 sit on the 4px spacing scale, which tailwind-merge already knows.
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["xs", "sm", "base", "md", "lg", "xl", "2xl"],
      radius: ["sm", "md", "lg", "xl"],
      shadow: ["sm", "md", "lg"],
      color: COLOR_TOKENS,
    },
  },
});

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
