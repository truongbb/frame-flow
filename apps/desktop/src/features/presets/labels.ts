import type { AutoRunUntil } from "@/lib/api/types";
import { hasMessage, translate } from "@/i18n";

/** Every auto-run stop, in pipeline order. */
export const AUTO_RUN_VALUES: AutoRunUntil[] = ["none", "extracted", "voiced", "preview_rendered"];
/** The auto-run stop in the active locale; a value the catalogue does not know is shown as received. */
export function autoRunLabel(v: AutoRunUntil): string {
  const key = `presets.options.autoRun.${v}`;
  return hasMessage(key) ? translate(key) : v;
}

/** A preset option in the active locale (`group` is a key under presets.options); a value the catalogue does not know is shown as received. */
export function presetOptionLabel(group: "extraction" | "separation", value: string): string {
  const key = `presets.options.${group}.${value}`;
  return hasMessage(key) ? translate(key) : value;
}
