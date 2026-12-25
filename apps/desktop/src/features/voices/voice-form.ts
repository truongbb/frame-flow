import { translate } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { toApiError } from "@/lib/use-resource";

/** The engine accepts a voice transcript of 1–500 characters. */
export const VOICE_TRANSCRIPT_MAX = 500;

/** Error text for a failed voice upload or edit: the engine's field errors first, translated where known. */
export function voiceErrorMessage(e: unknown): string {
  const err = toApiError(e);
  const fieldErrors = Object.values(err.fieldErrors).flat();
  return (fieldErrors.length ? fieldErrors : [err.message]).map((text) => engineText(translate, text)).join(" ");
}
