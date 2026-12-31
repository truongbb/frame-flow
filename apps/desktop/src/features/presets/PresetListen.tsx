import { useMemo } from "react";
import { ListenButton } from "@/features/editor/ListenButton";
import { useVolumePreview, type PreviewTrack } from "@/features/editor/use-volume-preview";
import { useVoiceUrl } from "@/features/voices/use-voice-url";
import { useT } from "@/i18n";

/**
 * Listen for the preset's voice volume. A preset has no video, so there is no original sound to mix: it plays the
 * preset's reference voice sample, repeating, at the voice volume (a level above 100% plays as 100%: a lone sound
 * cannot be louder). Shown only when the preset has a reference voice.
 */
export function PresetListen({ referenceVoiceId, voiceVolume }: { referenceVoiceId: string | null | undefined; voiceVolume: number }) {
  const t = useT();
  const url = useVoiceUrl(referenceVoiceId ?? null);
  const tracks = useMemo<PreviewTrack[]>(
    () => (url && url !== "failed" ? [{ key: "voice", url, gain: voiceVolume, loop: true }] : []),
    [url, voiceVolume],
  );
  const preview = useVolumePreview(tracks);
  if (!referenceVoiceId) return null;
  return <ListenButton preview={preview} help={t("studio.audio.listenVoiceOnly")} />;
}
