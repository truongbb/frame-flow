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
import type { EditorDraft } from "../model";
import { BUNDLED_FONT_URLS } from "./bundled-fonts";
import { computeStageLayout, type StageMode } from "./geometry";
import { SourceOverlay, OutputOverlay } from "./OverlayLayer";
import { SubtitleLayer, type CreateSubtitleRenderer } from "./SubtitleLayer";
import { useMediaUrl } from "./useMediaUrl";
import { PlayerBar } from "./PlayerBar";
import { AvSync, previewVolume } from "./sync";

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
    const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null);
    const bindVideo = useCallback((el: HTMLVideoElement | null) => {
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
    const stemMode = !renderedArtifactId && !originalView && musicMode !== "original" &&
      (musicMode !== "background_only" || !!manifest.voice_track.artifact_id);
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
      return () => {
        offs.forEach((off) => off());
        sync.dispose();
      };
    }, [videoEl, voiceMedia.url, bgMedia.url, vocalsMedia.url]);
    // Media element properties are intentionally synchronized imperatively.
    useEffect(() => {
      if (!videoEl) return;
      // eslint-disable-next-line react-hooks/immutability
      videoEl.playbackRate = renderedArtifactId
        ? 1
        : draft.render_spec.transform.speed;
      videoEl.preservesPitch = true;
      videoEl.muted = stemMode || muted;
      for (const track of [voice.current, background.current, vocals.current]) if (track) track.muted = muted;
      // A rendered file already contains the mixed voice/music levels. Applying
      // the source gain again would mute its voice when original audio is off.
      videoEl.volume = renderedArtifactId || originalView ? 1 : previewVolume(draft.render_spec.audio.original_volume);
      if (voice.current)
        voice.current.volume = previewVolume(
          draft.render_spec.audio.voice_volume,
        );
      if (background.current)
        background.current.volume = previewVolume(
          draft.render_spec.audio.original_volume,
        );
      if (vocals.current)
        vocals.current.volume = previewVolume(
          draft.render_spec.audio.vocals_volume,
        );
    }, [
      videoEl,
      renderedArtifactId,
      draft.render_spec.transform.speed,
      draft.render_spec.audio,
      stemMode,
      originalView,
      muted,
      // A track mounts once its address is known, and then needs its level too.
      voiceMedia.url,
      bgMedia.url,
      vocalsMedia.url,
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
      // Back on the fixed box, the captions of the last save no longer count.
      masks: draft.render_spec.subtitle_cover === "follow"
        ? draft.render_spec.masks
        : draft.render_spec.masks.map((m) => (m.captions?.length ? { ...m, captions: [] } : m)),
      positionMs,
      watermarks: draft.render_spec.watermarks,
      selectedId: props.selectedOverlayId,
      onSelect: props.onSelectOverlay,
      onMaskChange: props.onMaskChange,
      onWatermarkChange: props.onWatermarkChange,
    };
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
          }}
          className="absolute max-w-none object-fill"
          style={{
            left: layout.video.x,
            top: layout.video.y,
            width: layout.video.width,
            height: layout.video.height,
            transform:
              !renderedArtifactId && draft.render_spec.transform.mirror
                ? "scaleX(-1)"
                : undefined,
            clipPath:
              mode === "output" && !renderedArtifactId
                ? `inset(${((layout.content.y - layout.video.y) / layout.video.height) * 100}% ${((layout.video.x + layout.video.width - layout.content.x - layout.content.width) / layout.video.width) * 100}% ${((layout.video.y + layout.video.height - layout.content.y - layout.content.height) / layout.video.height) * 100}% ${((layout.content.x - layout.video.x) / layout.video.width) * 100}%)`
                : undefined,
          }}
        />
        {loading && (
          <div role="status" aria-label={t("studio.stage.videoLoading")} className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
            <span aria-hidden="true" className="size-10 animate-spin rounded-full border-4 border-white/25 border-t-white motion-reduce:animate-none" />
          </div>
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
                <SubtitleLayer
                  ass={ass}
                  fonts={fonts}
                  fallbackFont={draft.render_spec.subtitle_style.font_family}
                  video={videoEl}
                  box={layout.stage}
                  createRenderer={createRenderer}
                />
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
        {!renderedArtifactId && manifest.voice_track.state === "stale" && (
          <Badge variant="warn">{t("studio.stage.voiceStale")}</Badge>
        )}
        {props.barExtra}
      </PlayerBar>
      </div>
    );
  },
);
