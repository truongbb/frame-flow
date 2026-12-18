import { useState, type ReactNode } from "react";
import { useMediaUrl } from "@/lib/media-url";
import type { RegionEditorProps } from "./RegionEditor";

const ASPECTS = { "16:9": [1920, 1080], "9:16": [1080, 1920], "1:1": [1080, 1080] } as const;
type Aspect = keyof typeof ASPECTS;

/**
 * Supplies the frame a RegionEditor draws on: the video (muted, paused, seekable with "Frame time") when it resolves,
 * the thumbnail on video error or when there is no video, else a neutral frame with an aspect choice.
 */
export function FramePicker({ projectId, thumbnailArtifactId, videoArtifactId, width, height, children, controlsInChildren = false }: {
  projectId: string | null; thumbnailArtifactId: string | null; videoArtifactId: string | null;
  width: number | null; height: number | null; children(frame: RegionEditorProps["frame"], controls: ReactNode): ReactNode;
  controlsInChildren?: boolean;
}) {
  const videoUrl = useMediaUrl(projectId, videoArtifactId);
  const thumbUrl = useMediaUrl(projectId, thumbnailArtifactId);
  const [failedVideo, setFailedVideo] = useState<string | null>(null);
  const [timeMs, setTimeMs] = useState(0);
  const [durationMs, setDurationMs] = useState(0);
  const [aspect, setAspect] = useState<Aspect>(() => (width && height ? (height > width ? "9:16" : width === height ? "1:1" : "16:9") : "16:9"));
  const useVideo = !!videoUrl && failedVideo !== videoUrl;
  const src = useVideo ? videoUrl : thumbUrl;
  const neutral = !src;
  const [w, h] = width && height ? [width, height] : ASPECTS[aspect];
  const frame: RegionEditorProps["frame"] = useVideo ? { src, kind: "video", width: w, height: h, timeMs } : { src, kind: "image", width: w, height: h };
  const controls = <>
    {useVideo && <div className="frame-controls"><label className="frame-time">Frame time
      <input type="range" min={0} max={Math.max(durationMs, 0)} step={100} value={timeMs} onChange={(e) => setTimeMs(Number(e.target.value))} aria-label="Frame time" />
      <output>{(timeMs / 1000).toFixed(1)} s</output>
    </label><p className="field-help">Choose a frame with visible subtitles to position the boxes. This changes the preview frame only.</p></div>}
    {neutral && !(width && height) && <label className="form-label inline">Frame shape
      <select className="form-input" value={aspect} onChange={(e) => setAspect(e.target.value as Aspect)} aria-label="Frame shape">
        {Object.keys(ASPECTS).map((a) => <option key={a} value={a}>{a}</option>)}
      </select></label>}
  </>;
  return <div className="frame-picker"
    onLoadedMetadataCapture={(e) => { const v = e.target as HTMLVideoElement; if (Number.isFinite(v.duration)) setDurationMs(Math.floor(v.duration * 1000)); }}
    onErrorCapture={(e) => { if ((e.target as HTMLElement).tagName === "VIDEO" && videoUrl) setFailedVideo(videoUrl); }}>
    {children(frame, controls)}
    {!controlsInChildren && controls}
  </div>;
}
