import { useEffect, useMemo, useRef } from "react";
import { useMediaUrl } from "@/features/editor/preview/useMediaUrl";
import { useVolumePreview, type PreviewTrack, type VolumePreview } from "@/features/editor/use-volume-preview";
import type { PreviewManifest, RenderSpecValue } from "@/lib/api/types";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector, useStudioSpec } from "./use-studio-spec";

type Audio = NonNullable<RenderSpecValue["audio"]>;

/** The playhead moving this far while the sound plays means the video's own player was started or moved. */
const PLAYER_MOVED_MS = 300;
/** At the very end of the video there is nothing left to hear: it starts from the beginning. */
const END_MARGIN_MS = 500;

/** The artifact behind every sound of the mix; null: there is none. */
export interface MixSources {
  /** The video's own sound (the video file). Null when separated stems stand in for it. */
  original: string | null;
  background: string | null;
  vocals: string | null;
  /** The generated voice track, which runs in video time. */
  voice: string | null;
  /** The voice's reference clip, a short sample: used when there is no voice track yet. */
  sample: string | null;
}

/**
 * Which sounds the preview mixes. It follows the studio player (VideoCanvas) and the render (media/render/plan.py):
 * "original" plays the video's sound at the original level; a background mode plays the separated background (at the
 * original level) and, with vocals, the vocals, and the video's own sound only stands in while the stems are missing
 * (or, for "background only", while there is no voice yet to replace the speech).
 */
export function mixSources(audio: Audio, manifest: PreviewManifest | null, sampleArtifactId: string | null): MixSources {
  const mode = audio.music_mode;
  const separation = manifest?.separation ?? null;
  const voiceTrack = manifest?.voice_track.artifact_id ?? null;
  const separated = !!separation?.background_artifact_id && (mode !== "background_plus_vocals" || !!separation.vocals_artifact_id);
  const stems = mode !== "original" && separated && (mode !== "background_only" || !!voiceTrack);
  return {
    original: stems ? null : manifest?.playback?.artifact_id ?? manifest?.proxy_media?.artifact_id ?? null,
    background: stems ? separation?.background_artifact_id ?? null : null,
    vocals: stems && mode === "background_plus_vocals" ? separation?.vocals_artifact_id ?? null : null,
    voice: voiceTrack,
    sample: voiceTrack ? null : sampleArtifactId,
  };
}

/** The tracks for the media addresses that are ready, each with the gain the render gives it. */
export function mixTracks(audio: Audio, urls: Record<keyof MixSources, string | null>): PreviewTrack[] {
  const tracks: (PreviewTrack | null)[] = [
    urls.original ? { key: "original", url: urls.original, gain: audio.original_volume, timeline: true } : null,
    urls.background ? { key: "background", url: urls.background, gain: audio.original_volume, timeline: true } : null,
    urls.vocals ? { key: "vocals", url: urls.vocals, gain: audio.vocals_volume, timeline: true } : null,
    urls.voice ? { key: "voice", url: urls.voice, gain: audio.voice_volume, timeline: true } : null,
    urls.sample ? { key: "voice", url: urls.sample, gain: audio.voice_volume, loop: true } : null,
  ];
  return tracks.filter((t): t is PreviewTrack => t !== null);
}

/**
 * The studio's Listen for the mix sliders: the video's sound and the voice (the generated track from the playhead, or
 * the reference sample until there is one) at the levels being set. It silences the video's player when it starts and
 * stops when that player is started or moved, and while a save or another action holds the studio.
 */
export function useStudioVolumePreview(): VolumePreview {
  const { projectId, player, studio } = useStudioContext();
  const audio = useStudioSpec().audio;
  const manifest = useEditorState((e) => e.derivedResources?.preview ?? null);
  const sampleId = useStudioSelector((s) => s.localization()?.voice.reference_artifact_id ?? null);
  const blocked = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const currentMs = useStudio((s) => s.ui.currentMs);

  const ids = mixSources(audio, manifest, sampleId);
  const original = useMediaUrl(projectId, ids.original);
  const background = useMediaUrl(projectId, ids.background);
  const vocals = useMediaUrl(projectId, ids.vocals);
  const voice = useMediaUrl(projectId, ids.voice);
  const sample = useMediaUrl(projectId, ids.sample);
  const urls = { original: original.url, background: background.url, vocals: vocals.url, voice: voice.url, sample: sample.url };
  const tracks = useMemo(
    () => mixTracks(audio, urls),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [audio, urls.original, urls.background, urls.vocals, urls.voice, urls.sample],
  );

  const startedAt = useRef<number | null>(null);
  const durationMs = manifest?.duration_ms ?? null;
  const preview = useVolumePreview(tracks, {
    startS: () => {
      const ms = player.current?.currentMs() ?? studio.getState().ui.currentMs;
      return durationMs && ms >= durationMs - END_MARGIN_MS ? 0 : ms / 1000;
    },
    onStart: () => {
      player.current?.pause();
      startedAt.current = studio.getState().ui.currentMs;
    },
  });

  const { playing, stop } = preview;
  useEffect(() => {
    if (playing && startedAt.current !== null && Math.abs(currentMs - startedAt.current) > PLAYER_MOVED_MS) stop();
  }, [playing, currentMs, stop]);
  useEffect(() => {
    if (blocked) stop();
  }, [blocked, stop]);
  return preview;
}
