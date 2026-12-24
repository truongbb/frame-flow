// "#RRGGBBAA" (the engine's Color) ↔ "#rrggbb" (input[type=color]).

/** The "#rrggbb" an `input[type=color]` shows for an engine colour, or `fallback` when there is none. */
export const rgbOf = (c: string | null | undefined, fallback = "#000000") => (c ? `#${c.slice(1, 7)}` : fallback).toLowerCase();

/** The engine colour for a picked "#rrggbb": the old colour's alpha is kept, else `alpha` is used. */
export const withRgb = (rgb: string, old: string | null | undefined, alpha = "FF") => `#${rgb.slice(1).toUpperCase()}${old ? old.slice(7, 9) : alpha}`;

/** An engine colour's opacity in percent. */
export const opacityOf = (c: string) => Math.round((parseInt(c.slice(7, 9) || "FF", 16) / 255) * 100);

/** The same engine colour with an opacity in percent. */
export const withOpacity = (c: string, percent: number) =>
  `${c.slice(0, 7)}${Math.round((percent / 100) * 255).toString(16).toUpperCase().padStart(2, "0")}`;
