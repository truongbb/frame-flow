import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useNative } from "@/app/providers";
import { useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { components } from "@/lib/api/schema";
import type { PreviewManifest, PreviewGeometry } from "@/lib/api/types";
import { stageMasks, trimWindow, type EditorDraft } from "../model";
import { BUNDLED_FONT_URLS } from "./bundled-fonts";
import { computeStageLayout, type StageMode } from "./geometry";
import { SourceOverlay, OutputOverlay } from "./OverlayLayer";
import { SubtitleLayer, type CreateSubtitleRenderer } from "./SubtitleLayer";
import { useMediaUrl } from "./useMediaUrl";
import { PlayerBar } from "./PlayerBar";
import { AvSync, musicClock, previewScale, previewVolume } from "./sync";

const hasLines = (ass: string | null) => !!ass && /^Dialogue:/m.test(ass);

export interface VideoCanvasHandle {
  seek(ms: number): void;
  play(): void;
  pause(): void;
  currentMs(): number;
  toggle(): void;
}
export interface VideoCanvasProps {
  fillAvailableHeight?: boolean;
  projectId: string;
  manifest: PreviewManifest;
  draft: EditorDraft;
  ass: string | null;
  geometry: PreviewGeometry | null;
  mode: StageMode;
  renderedArtifactId: string | null;
  selectedOverlayId: string | null;
  onSelectOverlay(id: string | null): void;
  onMaskChange(m: components["schemas"]["Mask"], key: string): void;
  onWatermarkChange(w: components["schemas"]["Watermark"], key: string): void;
  onTime(ms: number): void;
  createRenderer?: CreateSubtitleRenderer;
  /** Extra controls at the end of the player bar. */
  barExtra?: ReactNode;
}
export const VideoCanvas = forwardRef<VideoCanvasHandle, VideoCanvasProps>(
  function VideoCanvas(props, ref) {
    const {
      projectId,
      manifest,
      draft,
      ass,
      geometry,
      mode,
      renderedArtifactId,
      onTime,
      createRenderer,
      fillAvailableHeight = false,
    } = props;
    const t = useT();
    const native = useNative();
    const video = useRef<HTMLVideoElement>(null);
    const voice = useRef<HTMLAudioElement>(null);
    const background = useRef<HTMLAudioElement>(null);
    const vocals = useRef<HTMLAudioElement>(null);
    const music = useRef<HTMLAudioElement>(null);
    const container = useRef<HTMLDivElement>(null);
    const [size, setSize] = useState({ width: 640, height: 360 });
    useEffect(() => {
      const el = container.current;
      if (!el || !globalThis.ResizeObserver) return;
      const observer = new ResizeObserver((entries) => {
        const width = entries[0]?.contentRect.width;
        if (width && width > 0)
          setSize({
            width,
            height: fillAvailableHeight
              ? Math.max(180, entries[0]?.contentRect.height ?? 360)
              : Math.max(240, Math.min(540, (width * 9) / 16)),
          });
      });
      observer.observe(fillAvailableHeight && el.parentElement ? el.parentElement : el);
      return () => observer.disconnect();
    }, [fillAvailableHeight]);
    const [positionMs, setPositionMs] = useState(0);
    const [muted, setMuted] = useState(false);
    const speed = renderedArtifactId ? 1 : draft.render_spec.transform.speed;
    const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null);
    const bindVideo = useCallback((el: HTMLVideoElement | null) => {
      // A video that leaves the page must stop: WebKit keeps a detached element sounding. Leaving the route, the
      // studio or the preview unmounts it without any pause event of its own.
      if (!el) video.current?.pause();
      video.current = el;
      setVideoEl(el);
    }, []);
    const [fallback, setFallback] = useState<{
      key: string;
      proxy: boolean;
      failed: boolean;
    }>({ key: "", proxy: false, failed: false });
    const initialId =
      renderedArtifactId ?? manifest.playback?.artifact_id ?? null;
    const mediaKey = `${projectId}:${initialId}`;
    const usingProxy = fallback.key === mediaKey && fallback.proxy;
    const failed = fallback.key === mediaKey && fallback.failed;
    const artifactId = usingProxy
      ? (manifest.proxy_media?.artifact_id ?? null)
      : initialId;
    const media = useMediaUrl(projectId, artifactId);
    // The frame is black until the first picture is decoded; the address it was decoded for tells a new video apart.
    const [shownUrl, setShownUrl] = useState<string | null>(null);
    const unreachable = !!media.error && !media.url;
    const loading = !!artifactId && !failed && !unreachable && (!media.url || shownUrl !== media.url);
    const markShown = () => setShownUrl(media.url);
    // The original view plays the untouched original sound: no voice and no separated tracks.
    const originalView = mode === "source";
    const voiceMedia = useMediaUrl(
      projectId,
      renderedArtifactId || originalView ? null : (manifest.voice_track.artifact_id ?? null),
    );
    // "Background only" takes the speech out for the voice to replace: without a voice yet, the original sound plays.
    const musicMode = draft.render_spec.audio.music_mode;
    // Before the audio is separated there are no tracks to play, and muting the video would leave it silent.
    const separated = !!manifest.separation?.background_artifact_id &&
      (musicMode !== "background_plus_vocals" || !!manifest.separation.vocals_artifact_id);
    const stemMode = !renderedArtifactId && !originalView && musicMode !== "original" && separated &&
      (musicMode !== "background_only" || !!manifest.voice_track.artifact_id);
    const originalStandsIn = !renderedArtifactId && !originalView && musicMode !== "original" && !stemMode;
    const originalSoundAudible = originalStandsIn && !muted && draft.render_spec.audio.original_volume > 0;
    const bgMedia = useMediaUrl(
      projectId,
      stemMode ? (manifest.separation?.background_artifact_id ?? null) : null,
    );
    const vocalsMedia = useMediaUrl(
      projectId,
      stemMode && musicMode === "background_plus_vocals"
        ? (manifest.separation?.vocals_artifact_id ?? null)
        : null,
    );
    // Added music and the trim are part of the edited view only.
    const edited = !renderedArtifactId && !originalView;
    const addedMusic = useMediaUrl(projectId, edited ? (draft.render_spec.audio.music_artifact_id ?? null) : null);
    const durationMs = draft.base.duration_ms ?? null;
    const kept = edited && durationMs ? trimWindow(draft.render_spec.transform, durationMs) : null;
    const keptStart = (kept?.startMs ?? 0) / 1000;
    // No limit when the end is the video's own: the file may run a few frames longer than the stored duration.
    const keptEnd = kept && durationMs && kept.endMs < durationMs ? kept.endMs / 1000 : Infinity;
    const [fonts, setFonts] = useState<Record<string, string>>({});
    const fontKey = JSON.stringify(manifest.fonts);
    useEffect(() => {
      let active = true;
      void Promise.all(
        manifest.fonts.map(
          async (f) =>
            [
              f.family.toLowerCase(),
              f.bundled_file
                ? (BUNDLED_FONT_URLS[f.bundled_file] ?? "")
                : f.artifact_id
                  ? await native.requestMediaUrl(projectId, f.artifact_id)
                  : "",
            ] as const,
        ),
      ).then((pairs) => {
        if (active)
          setFonts(Object.fromEntries(pairs.filter(([, url]) => url)));
      });
      return () => {
        active = false;
      };
    }, [native, projectId, fontKey]); // eslint-disable-line react-hooks/exhaustive-deps
    useImperativeHandle(
      ref,
      () => ({
        seek(ms) {
          setPositionMs(ms);
          if (video.current) video.current.currentTime = ms / 1000;
        },
        play() {
          void video.current?.play().catch(() => undefined);
        },
        pause() {
          video.current?.pause();
        },
        toggle() {
          const v = video.current;
          if (v) {
            if (v.paused) void v.play().catch(() => undefined);
            else v.pause();
          }
        },
        currentMs() {
          return (video.current?.currentTime ?? 0) * 1000;
        },
      }),
      [],
    );
    useEffect(() => {
      if (!videoEl) return;
      const sync = new AvSync(videoEl);
      const offs = [voice.current, background.current, vocals.current]
        .filter((a): a is HTMLAudioElement => a !== null)
        .map((a) => sync.addSlave(a));
      const added = music.current;
      if (added) offs.push(sync.addSlave(added, musicClock({ startS: keptStart, endS: keptEnd, speed, lengthS: () => added.duration })));
      return () => {
        offs.forEach((off) => off());
        sync.dispose();
      };
    }, [videoEl, voiceMedia.url, bgMedia.url, vocalsMedia.url, addedMusic.url, keptStart, keptEnd, speed]);
    // The edited view plays the kept part only: it stops at its end, and Play starts inside it.
    useEffect(() => {
      const el = video.current;
      if (!el || (keptStart === 0 && keptEnd === Infinity)) return;
      let id = 0;
      const stopAtEnd = () => {
        if (el.paused || el.currentTime < keptEnd) return;
        el.pause();
        el.currentTime = keptEnd;
      };
      const watch = () => {
        stopAtEnd();
        if (!el.paused) id = requestAnimationFrame(watch);
      };
      const onPlay = () => {
        if (el.currentTime < keptStart || el.currentTime >= keptEnd - 0.05) el.currentTime = keptStart;
        cancelAnimationFrame(id);
        id = requestAnimationFrame(watch);
      };
      if (!el.paused) onPlay();
      el.addEventListener("play", onPlay);
      // Frames are not drawn while the window is hidden, but the sound goes on.
      el.addEventListener("timeupdate", stopAtEnd);
      return () => {
        cancelAnimationFrame(id);
        el.removeEventListener("play", onPlay);
        el.removeEventListener("timeupdate", stopAtEnd);
      };
    }, [videoEl, keptStart, keptEnd]);
    // Media element properties are intentionally synchronized imperatively.
    useEffect(() => {
      if (!videoEl) return;
      // eslint-disable-next-line react-hooks/immutability
      videoEl.playbackRate = speed;
      videoEl.preservesPitch = true;
      videoEl.muted = stemMode || muted;
      const audio = draft.render_spec.audio;
      const tracks = ([[voice.current, audio.voice_volume], [background.current, audio.original_volume],
        [vocals.current, audio.vocals_volume], [music.current, audio.music_volume]] as const)
        .flatMap(([el, gain]) => (el ? [{ el, gain }] : []));
      // A rendered file already contains the mixed voice/music levels. Applying
      // the source gain again would mute its voice when original audio is off.
      const plain = !!renderedArtifactId || originalView;
      const scale = previewScale([...tracks.map((track) => track.gain), ...(plain || stemMode ? [] : [audio.original_volume])]);
      videoEl.volume = plain ? 1 : previewVolume(audio.original_volume, scale);
      for (const { el, gain } of tracks) {
        el.muted = muted;
        el.volume = previewVolume(gain, scale);
      }
    }, [
      videoEl,
      renderedArtifactId,
      speed,
      draft.render_spec.audio,
      stemMode,
      originalView,
      muted,
      // A track mounts once its address is known, and then needs its level too.
      voiceMedia.url,
      bgMedia.url,
      vocalsMedia.url,
      addedMusic.url,
    ]);
    const retried = useRef<string | null>(null);
    const remembered = useRef(0);
    const onError = async () => {
      const v = video.current;
      if (!v) return;
      remembered.current = v.currentTime;
      if (retried.current !== artifactId) {
        retried.current = artifactId;
        const url = await media.renew();
        if (url) {
          v.src = url;
          v.load();
          return;
        }
      }
      if (
        !renderedArtifactId &&
        !usingProxy &&
        manifest.proxy_media?.artifact_id &&
        manifest.proxy_media.artifact_id !== artifactId
      )
        setFallback({ key: mediaKey, proxy: true, failed: false });
      else setFallback({ key: mediaKey, proxy: usingProxy, failed: true });
    };
    const masks = useMemo(() => stageMasks(draft.render_spec, draft.segments), [draft.render_spec, draft.segments]);
    const layout = useMemo(
      () =>
        geometry
          ? computeStageLayout(
              geometry,
              !!(!renderedArtifactId && draft.render_spec.transform.mirror),
              size,
              renderedArtifactId ? "output" : mode,
            )
          : null,
      [
        geometry,
        draft.render_spec.transform.mirror,
        mode,
        renderedArtifactId,
        size,
      ],
    );
    if (!layout || !geometry)
      return (
        <div className="relative w-full">
          <p className="text-muted">{t("studio.stage.geometryUnavailable")}</p>
        </div>
      );
    const overlays = {
      layout,
      geometry,
      projectId,
      masks,
      positionMs,
      watermarks: draft.render_spec.watermarks,
      subtitleStyle: draft.render_spec.subtitle_style,
      segments: draft.segments,
      subtitleMaskId: draft.render_spec.subtitle_box_mask_id,
      subtitleBox: draft.render_spec.subtitle_box,
      regions: draft.render_spec.subtitle_regions,
      selectedId: props.selectedOverlayId,
      onSelect: props.onSelectOverlay,
      onMaskChange: props.onMaskChange,
      onWatermarkChange: props.onWatermarkChange,
    };
    // What of the video shows: the kept crop in the edited view, all of it otherwise. A clipped box rather than
    // clip-path on the video itself, and the mirror on the box, so an off-centre crop is flipped after it is cut.
    const shown = renderedArtifactId ? layout.stage : mode === "output" ? layout.content : layout.stage;
    const picture = renderedArtifactId ? layout.stage : layout.video;
    const cutHere = positionMs < keptStart * 1000 - 40 || positionMs > keptEnd * 1000 + 40;
    const seek = (ms: number) => {
      setPositionMs(ms);
      onTime(ms);
      if (video.current) video.current.currentTime = ms / 1000;
    };
    return (
      <div className={cn("flex min-w-0 flex-col", fillAvailableHeight && "h-full min-h-0")}>
      <div className={cn("min-w-0", fillAvailableHeight && "min-h-0 flex-1 overflow-hidden")}>
      <div
        ref={container}
        className="relative w-full bg-media"
        style={{ height: size.height }}
      >
        {(!initialId || unreachable) && <p className="text-muted">{t("studio.stage.mediaMissing")}</p>}
        <div
          data-layer="video"
          className="absolute overflow-hidden"
          style={{
            left: shown.x,
            top: shown.y,
            width: shown.width,
            height: shown.height,
            transform: edited && draft.render_spec.transform.mirror ? "scaleX(-1)" : undefined,
          }}
        >
        <video
          ref={bindVideo}
          src={media.url ?? undefined}
          playsInline
          preload="auto"
          aria-label={t("studio.stage.videoPreview")}
          aria-busy={loading}
          onLoadedData={markShown}
          onPlaying={markShown}
          onError={() => void onError()}
          onTimeUpdate={(e) => {
            const ms = e.currentTarget.currentTime * 1000;
            setPositionMs(ms);
            onTime(ms);
          }}
          onLoadedMetadata={(e) => {
            if (remembered.current)
              e.currentTarget.currentTime = remembered.current;
            else if (keptStart > 0) e.currentTarget.currentTime = keptStart;
          }}
          className="absolute max-w-none object-fill"
          style={{
            left: picture.x - shown.x,
            top: picture.y - shown.y,
            width: picture.width,
            height: picture.height,
          }}
        />
        </div>
        {loading && (
          <div role="status" aria-label={t("studio.stage.videoLoading")} className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
            <span aria-hidden="true" className="size-10 animate-spin rounded-full border-4 border-white/25 border-t-white motion-reduce:animate-none" />
          </div>
        )}
        {/* The parts a trim leaves out stay viewable while paused, to choose the start and end again. */}
        {cutHere && !loading && (
          <p role="status" className="pointer-events-none absolute inset-x-0 top-2 z-10 mx-auto w-fit rounded-md bg-black/75 px-2 py-1 text-sm text-white">
            {t("studio.stage.trimmedPart")}
          </p>
        )}
        {failed && (
          <p role="alert" className="relative text-danger">
            {t("studio.stage.needsProxy")}
          </p>
        )}
        {!renderedArtifactId && (
          <>
            <SourceOverlay {...overlays} />
            {mode === "output" && (
              <>
                {/* Without a line there is nothing to draw, and a canvas that is never drawn can cover the video in
                    black (WebView2 on Windows, on a video that was just downloaded). */}
                {hasLines(ass) && <SubtitleLayer
                  ass={ass}
                  fonts={fonts}
                  fallbackFont={draft.render_spec.subtitle_style.font_family}
                  video={videoEl}
                  box={layout.stage}
                  createRenderer={createRenderer}
                />}
                <OutputOverlay {...overlays} />
              </>
            )}
            {voiceMedia.url && (
              <audio
                aria-label={t("studio.stage.voiceTrack")}
                ref={voice}
                src={voiceMedia.url}
              />
            )}{" "}
            {bgMedia.url && (
              <audio
                aria-label={t("studio.stage.backgroundAudio")}
                ref={background}
                src={bgMedia.url}
              />
            )}{" "}
            {vocalsMedia.url && (
              <audio
                aria-label={t("studio.stage.originalVocals")}
                ref={vocals}
                src={vocalsMedia.url}
              />
            )}{" "}
            {addedMusic.url && (
              <audio
                aria-label={t("studio.stage.addedMusic")}
                ref={music}
                src={addedMusic.url}
                loop
              />
            )}
          </>
        )}
      </div>
      </div>
      <PlayerBar video={videoEl} positionMs={positionMs} durationMs={draft.base.duration_ms ?? null} muted={muted}
        onSeek={seek} onMute={setMuted} fullscreen={!!renderedArtifactId}>
        {!renderedArtifactId && !manifest.voice_track.artifact_id && (
          <Badge variant="neutral" title={t("studio.stage.voiceUnavailableHint")}>{t("studio.stage.voiceUnavailable")}</Badge>
        )}
        {originalSoundAudible && (
          <Badge variant="neutral" title={t("studio.stage.originalSoundHint")}>{t("studio.stage.originalSound")}</Badge>
        )}
        {!renderedArtifactId && manifest.voice_track.state === "stale" && (
          <Badge variant="warn">{t("studio.stage.voiceStale")}</Badge>
        )}
        {props.barExtra}
      </PlayerBar>
      </div>
    );
  },
);
