// "#RRGGBBAA" (the engine's Color) ↔ "#rrggbb" (input[type=color]), moved from VideoSetupPage.tsx:60-62.

/** The "#rrggbb" an `input[type=color]` shows for an engine colour, or `fallback` when there is none. */
export const rgbOf = (c: string | null | undefined, fallback = "#000000") => (c ? `#${c.slice(1, 7)}` : fallback).toLowerCase();

/** The engine colour for a picked "#rrggbb": the old colour's alpha is kept, else `alpha` is used. */
export const withRgb = (rgb: string, old: string | null | undefined, alpha = "FF") => `#${rgb.slice(1).toUpperCase()}${old ? old.slice(7, 9) : alpha}`;
