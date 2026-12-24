import { useEffect, useState, type ReactNode } from "react";
import { Slider } from "@/components/ui/slider";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { formatDurationMs } from "@/i18n/format";
import { useLocale, useT } from "@/i18n";

/** WebKit's own video fullscreen, for windows where the page itself may not go fullscreen. */
type FullscreenVideo = HTMLVideoElement & { webkitSupportsFullscreen?: boolean; webkitEnterFullscreen?(): void };

/**
 * Play, seek, time and mute under the video. The browser's own controls sit on the picture, under the overlays, and
 * WebKit drops the seek bar when the picture is narrow, as every portrait video is here.
 */
export function PlayerBar({ video, positionMs, durationMs, muted, onSeek, onMute, fullscreen = false, children }: {
  video: HTMLVideoElement | null; positionMs: number;
  /** Used until the file's own duration is known. */
  durationMs: number | null;
  muted: boolean; onSeek(ms: number): void; onMute(muted: boolean): void; fullscreen?: boolean;
  /** Shown at the end of the bar. */
  children?: ReactNode;
}) {
  const t = useT();
  const { locale } = useLocale();
  const [playing, setPlaying] = useState(false);
  const [fileMs, setFileMs] = useState<number | null>(null);
  useEffect(() => {
    if (!video) return;
    const sync = () => {
      setPlaying(!video.paused && !video.ended);
      setFileMs(Number.isFinite(video.duration) && video.duration > 0 ? video.duration * 1000 : null);
    };
    sync();
    const events = ["play", "pause", "ended", "durationchange", "loadedmetadata", "emptied"];
    events.forEach((name) => video.addEventListener(name, sync));
    return () => events.forEach((name) => video.removeEventListener(name, sync));
  }, [video]);
  const total = fileMs ?? durationMs ?? 0;
  const position = Math.min(positionMs, total);
  const canFullscreen = fullscreen && !!video && (document.fullscreenEnabled || !!(video as FullscreenVideo).webkitSupportsFullscreen);
  const enterFullscreen = () => {
    const el = video as FullscreenVideo;
    if (document.fullscreenEnabled) void el.requestFullscreen().catch(() => undefined);
    else el.webkitEnterFullscreen?.();
  };
  return (
    <div role="group" aria-label={t("studio.stage.player")} className="flex shrink-0 items-center gap-2 pt-2">
      <IconButton icon={playing ? Icons.pause : Icons.start} size="sm" label={playing ? "studio.stage.pause" : "studio.stage.play"} disabled={!video}
        onClick={() => { if (!video) return; if (video.paused) void video.play().catch(() => undefined); else video.pause(); }} />
      <Slider aria-label={t("studio.stage.seek")} min={0} max={Math.max(total, 1)} step={100} value={[position]} disabled={total <= 0}
        onValueChange={([ms]) => onSeek(ms)} />
      <span className="shrink-0 text-xs text-muted-strong tabular-nums">{formatDurationMs(position, locale)} / {formatDurationMs(total, locale)}</span>
      <IconButton icon={muted ? Icons.muted : Icons.volume} size="sm" label={muted ? "studio.stage.unmute" : "studio.stage.mute"} aria-pressed={muted} onClick={() => onMute(!muted)} />
      {canFullscreen && <IconButton icon={Icons.fullscreen} size="sm" label="studio.stage.fullscreen" onClick={enterFullscreen} />}
      {children}
    </div>
  );
}
