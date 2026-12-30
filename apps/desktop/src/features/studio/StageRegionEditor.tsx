import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useT, type MessageKey } from "@/i18n";
import type { SubtitleStyle } from "@/lib/api/types";
import { ensureSubtitleSampleFaces, SUBTITLE_SAMPLE_FAMILY } from "@/features/editor/preview/bundled-fonts";
import { WatermarkContent } from "@/features/editor/preview/WatermarkContent";
import { usePlacementVersion } from "@/features/editor/preview/watermark-measure";
import type { NormRect } from "@/lib/geometry";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect } from "@/lib/ui/RegionEditor";
import { cn } from "@/lib/utils";
import {
  boxesFromSpec, newId, REGION_BOX_PREFIX, SAMPLE_LINE, SUBTITLE_BOX_ID, type SetupBoxKind,
} from "@/features/sources/video-setup-model";
import type { DrawTarget } from "./studio-store";
import { drawnWatermarkRect, outputSize, selectBox, writeBoxes } from "./setup-boxes";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { useStudioSpec } from "./use-studio-spec";

const KIND: Record<SetupBoxKind, { label: MessageKey; tone: EditableRect["tone"] }> = {
  subtitle: { label: "studio.stage.boxes.subtitle", tone: "region" },
  logo: { label: "studio.stage.boxes.logo", tone: "mask" },
  watermark: { label: "studio.stage.boxes.watermark", tone: "watermark" },
};
/** The id RegionEditor gives a second subtitle box while one exists; it replaces the old one as SUBTITLE_BOX_ID. */
const NEW_SUBTITLE_ID = "subtitle-box-new";
/** Room under the frame for RegionEditor's status line. */
const STATUS_LINE_PX = 24;
const rgbOf = (c: string | null | undefined, fallback = "#000000") => (c ? `#${c.slice(1, 7)}` : fallback).toLowerCase();

/** Corner radius of the sample's background in `cqh` of its box: the style's px in output pixels, like the font size. */
function boxRadius(style: SubtitleStyle, boxPx: number): string | undefined {
  if (style.background_shape === "pill") return "9999px";
  if (style.background_shape === "rounded") return `${(style.background_radius_px / boxPx) * 100}cqh`;
  return undefined;
}

/** Approximates the Vietnamese line inside the box (the engine's ASS placement is exact; this is the drawing aid). */
export function SubtitleSample({ style, rect, frameHeight }: { style: SubtitleStyle; rect: NormRect; frameHeight: number }) {
  const boxPx = Math.max(rect.height * frameHeight, 1);
  useEffect(ensureSubtitleSampleFaces, []);
  return <div aria-hidden="true" className="pointer-events-none absolute inset-0 container-size flex items-end justify-center overflow-hidden pb-1">
    <span className="max-w-full px-1 text-center leading-tight whitespace-normal" style={{
      fontFamily: `"${SUBTITLE_SAMPLE_FAMILY}", "Noto Sans", sans-serif`,
      fontWeight: style.font_weight ?? 400,
      fontSize: `${(style.font_size_px / boxPx) * 100}cqh`,
      color: rgbOf(style.primary_color, "#ffffff"),
      background: !style.background_rgba ? "transparent" : style.background_end_rgba
        ? `linear-gradient(${style.background_direction === "vertical" ? "to bottom" : "to right"}, ${style.background_rgba}, ${style.background_end_rgba})`
        : style.background_rgba,
      borderRadius: style.background_rgba ? boxRadius(style, boxPx) : undefined,
      // The engine pads the box by a fifth of the font size.
      padding: style.background_rgba ? "0.1em 0.2em" : undefined,
      WebkitTextStroke: style.outline_px ? `${Math.min(style.outline_px, 4) / 2}px ${rgbOf(style.outline_color)}` : undefined,
    }}>{SAMPLE_LINE}</span>
  </div>;
}

/** Lets the frame grow to the height it is given (RegionEditor caps it with `--region-max-height`, 420px by default). */
function FittedFrame({ children }: { children: ReactNode }) {
  const area = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  useEffect(() => {
    const el = area.current;
    if (!el || !globalThis.ResizeObserver) return;
    const observer = new ResizeObserver(([entry]) => {
      const h = entry.contentRect.height;
      if (h > 0) setHeight(Math.max(0, h - STATUS_LINE_PX));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return <div ref={area} className="min-h-0 flex-1"
    style={height === null ? undefined : ({ "--region-max-height": `${height}px` } as CSSProperties)}>{children}</div>;
}

/**
 * Draws the setup boxes on a still frame through `writeBoxes`: a new subtitle box replaces
 * the old one and sizes an untouched font, logos and watermarks accumulate. The OCR search area is the subtitle box, so
 * `target` "boxes" covers it. Every change goes through studio.editSpec, whichever side owns the spec.
 */
export function StageRegionEditor({ target }: { target: DrawTarget }) {
  const t = useT();
  const ctx = useStudioContext();
  const { projectId } = ctx;
  const detail = useStudio((s) => s.detail);
  const kind = useStudio((s) => s.ui.boxKind);
  const selectedId = useStudio((s) => s.ui.selectedBoxId);
  // Like the panel fieldset: no box edits while the AI holds the video, a save runs or a run action starts.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  const blocked = studioBlocked || editorSaving;
  const spec = useStudioSpec();
  // A placed watermark's rect depends on its image size or text metrics, which its content reports once loaded.
  usePlacementVersion();
  if (!detail) return null;
  const size = outputSize(spec, detail.source);
  const marks = new Map((spec.watermarks ?? []).map((w) => [w.id, w]));
  // Watermark boxes are drawn where the export puts them; `writeBoxes` tells a moved box from an untouched one.
  const boxes = target === "boxes"
    ? boxesFromSpec(spec).map((b) => { const w = marks.get(b.id); return b.kind === "watermark" && w?.placement ? { ...b, rect: drawnWatermarkRect(w, size) } : b; })
    : [];

  // RegionEditor reports once per finished draw or move, arrow key or Delete (which removes the selected box; the
  // panel's remove buttons share writeBoxes). The key is not a "gesture:" one, so only edits within the 1 s window
  // (a burst of arrow keys) share an undo step; each draw, move or Delete is its own (history.ts:31-35).
  const updateBoxes = (rects: EditableRect[], frameHeight: number) => {
    if (!blocked) writeBoxes(ctx, rects, frameHeight, "stage:boxes");
  };

  const { source } = detail;
  return <FramePicker projectId={projectId} thumbnailArtifactId={detail.thumbnail_artifact_id}
    videoArtifactId={detail.proxy_artifact_id ?? detail.source_artifact_id}
    width={source.width ?? null} height={source.height ?? null} controlsInChildren>
    {(frame, controls) => <div className="flex h-full min-h-0 flex-col gap-1">
      <FittedFrame>
        {/* While blocked the editor takes no pointer input, so no rect is drawn only to vanish on release. */}
        <div aria-disabled={blocked} className={cn(blocked && "pointer-events-none opacity-60")}>
        <RegionEditor label={t(KIND[kind].label)} defaultTone={KIND[kind].tone} frame={frame} rects={boxes} selectedId={selectedId}
          onSelect={(id) => {
            const next = id === NEW_SUBTITLE_ID ? SUBTITLE_BOX_ID : id;
            // Only boxes that exist can be selected; updateBoxes selects the one it just drew.
            if (next === null || boxes.some((b) => b.id === next)) selectBox(ctx, next);
          }}
          maxRects={100} onChange={(rects) => updateBoxes(rects, frame.height)}
          createId={() => (kind === "subtitle" ? (boxes.some((b) => b.kind === "subtitle") ? NEW_SUBTITLE_ID : SUBTITLE_BOX_ID) : newId())}
          renderRect={(r) => {
            if (r.id === SUBTITLE_BOX_ID || r.id.startsWith(REGION_BOX_PREFIX)) {
              const regional = spec.subtitle_regions.find((region) => `${REGION_BOX_PREFIX}${region.id}` === r.id);
              return <SubtitleSample style={regional?.style ?? spec.subtitle_style} rect={r.rect} frameHeight={frame.height} />;
            }
            const watermark = spec.watermarks?.find((w) => w.id === r.id);
            return watermark ? <WatermarkContent projectId={projectId} watermark={{ ...watermark, rect: r.rect }}
              outputHeight={spec.transform.target_height ?? frame.height} subtitleStyle={spec.subtitle_style} /> : null;
          }} />
        </div>
      </FittedFrame>
      {controls}
      <p className="text-xs text-muted">{t("studio.stage.drawHint")}</p>
    </div>}
  </FramePicker>;
}
