import type { T } from "@/i18n";
import { engineText } from "@/i18n/engine";

/** User-facing one-line explanation; raw provider/validation payloads stay in technical details. */
export function compactAIRunError(t: T, detail: string | null | undefined): string {
  if (!detail) return t("studio.ai.run.unknownError");
  if (/speech plan references inactive|current segment IDs|invalid editor commands|segment state/i.test(detail)) {
    return t("studio.ai.run.refreshSubtitleState");
  }
  const translated = engineText(t, detail);
  return translated.length > 180 ? `${translated.slice(0, 177)}…` : translated;
}
