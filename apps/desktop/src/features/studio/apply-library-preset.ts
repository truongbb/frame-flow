import type { StoreApi } from "zustand";
import type { T } from "@/i18n";
import type { ApiLike } from "@/lib/api/api-like";
import type { Preset } from "@/lib/api/types";
import { notify } from "@/lib/ui/notifications";
import { fetchVoiceBlob, listVoices } from "@/features/voices/api";
import type { PendingReferenceInput, StudioState } from "./studio-store";

/**
 * Applies a library preset to the studio: its drafts, and its library voice as the clip waiting for Save. The voice is
 * fetched first, so a failure changes nothing. A voice that is gone or needs replacing is skipped, with a warning. When
 * the video already has the voice, a clip picked before is dropped, or Save would replace the voice with it.
 */
export async function applyLibraryPreset(api: ApiLike, studio: StoreApi<StudioState>, preset: Preset, t: T): Promise<void> {
  const voiceId = preset.voice?.reference_asset_id ?? null;
  let voice: PendingReferenceInput | null = null;
  if (voiceId) {
    const found = (await listVoices(api)).find((v) => v.id === voiceId);
    const own = studio.getState().localization()?.voice;
    if (!found || found.needs_replacement) notify(t("studio.presetChip.voiceUnavailable"), "warning");
    // The video already has this clip: nothing to copy again.
    else if (own?.reference_sha256 && own.reference_sha256 === found.sha256) voice = { file: null, transcript: "" };
    else {
      const blob = await fetchVoiceBlob(api, found.id);
      voice = { file: new File([blob], `${found.name}.wav`, { type: blob.type || "audio/wav" }), transcript: found.transcript, libraryVoiceId: found.id };
    }
  }
  if (!studio.getState().extraction.form) throw new Error(t("studio.save.notLoaded"));
  if (studio.getState().saving) throw new Error(t("studio.presetChip.busySaving"));
  studio.getState().applyPresetValue(preset, voice);
}
