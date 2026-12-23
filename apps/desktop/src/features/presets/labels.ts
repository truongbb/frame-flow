import type { AutoRunUntil } from "@/lib/api/types";
import { translate } from "@/i18n";

/** Every auto-run stop, in pipeline order. */
export const AUTO_RUN_VALUES: AutoRunUntil[] = ["none", "extracted", "voiced", "preview_rendered"];
/** The auto-run stop in the active locale. */
export function autoRunLabel(v: AutoRunUntil): string {
  return translate(`presets.options.autoRun.${v}`);
}
