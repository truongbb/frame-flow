import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useT, type MessageKey } from "@/i18n";
import type { SubtitleStyle } from "@/lib/api/types";
import type { NormRect } from "@/lib/geometry";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect } from "@/lib/ui/RegionEditor";
import { cn } from "@/lib/utils";
import {
  applyBoxes, boxesFromSpec, DEFAULT_FONT_SIZE_PX, fontSizeForBox, newId, SAMPLE_LINE, SUBTITLE_BOX_ID,
  type SetupBox, type SetupBoxKind,
} from "@/features/sources/video-setup-model";
import type { DrawTarget } from "./studio-store";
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

/** Approximates the Vietnamese line inside the box (the engine's ASS placement is exact; this is the drawing aid). */
export function SubtitleSample({ style, rect, frameHeight }: { style: SubtitleStyle; rect: NormRect; frameHeight: number }) {
  const boxPx = Math.max(rect.height * frameHeight, 1);
  return <div aria-hidden="true" className="pointer-events-none absolute inset-0 flex items-end justify-center overflow-hidden"
    style={{ containerType: "size", paddingBottom: "4%" }}>
    <span className="max-w-full px-1 text-center leading-tight font-semibold whitespace-normal" style={{
      fontSize: `${(style.font_size_px / boxPx) * 100}cqh`,
      color: rgbOf(style.primary_color, "#ffffff"),
      background: style.background_rgba ? rgbOf(style.background_rgba) : "transparent",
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
 * Draws the setup boxes on a still frame (VideoSetupPage.tsx:141-163): a new subtitle box replaces the old one and
 * sizes an untouched font, logos and watermarks accumulate. The OCR search area is the subtitle box, so `target`
 * "boxes" covers it. Every change goes through studio.editSpec, whichever side owns the spec.
 */
export function StageRegionEditor({ target }: { target: DrawTarget }) {
  const t = useT();
  const { studio, projectId } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const kind = useStudio((s) => s.ui.boxKind);
  const selectedId = useStudio((s) => s.ui.selectedBoxId);
  // Like the panel fieldset: no box edits while the AI holds the video, a save runs or a run action starts.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  const blocked = studioBlocked || editorSaving;
  const spec = useStudioSpec();
  if (!detail) return null;
  const boxes = target === "boxes" ? boxesFromSpec(spec) : [];

  const updateBoxes = (rects: EditableRect[], frameHeight: number) => {
    if (blocked) return;
    const known = new Map(boxes.map((b) => [b.id, b.kind]));
    const created = rects.filter((r) => !known.has(r.id));
    const drewSubtitle = created.length > 0 && kind === "subtitle";
    const next: SetupBox[] = rects
      // A newly drawn subtitle box replaces the previous one; logos and watermarks accumulate.
      .filter((r) => !(drewSubtitle && known.get(r.id) === "subtitle"))
      .map((r) => {
        const k = known.get(r.id) ?? kind;
        return { ...r, kind: k, id: k === "subtitle" ? SUBTITLE_BOX_ID : r.id };
      });
    studio.getState().editSpec((s) => {
      const nextSpec = applyBoxes(s, next);
      const firstBox = !s.subtitle_box && nextSpec.subtitle_box;
      // Plan B §4.1: an untouched size follows the first box drawn (two lines fit in the box).
      if (!firstBox || nextSpec.subtitle_style.font_size_px !== DEFAULT_FONT_SIZE_PX) return nextSpec;
      return { ...nextSpec, subtitle_style: { ...nextSpec.subtitle_style, font_size_px: fontSizeForBox(firstBox.height * frameHeight) } };
    }, "gesture:boxes");
    const made = created[0];
    if (made) studio.getState().setUi({ selectedBoxId: kind === "subtitle" ? SUBTITLE_BOX_ID : made.id });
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
            if (next === null || boxes.some((b) => b.id === next)) studio.getState().setUi({ selectedBoxId: next });
          }}
          maxRects={100} onChange={(rects) => updateBoxes(rects, frame.height)}
          createId={() => (kind === "subtitle" ? (boxes.some((b) => b.kind === "subtitle") ? NEW_SUBTITLE_ID : SUBTITLE_BOX_ID) : newId())}
          renderRect={(r) => (r.id === SUBTITLE_BOX_ID ? <SubtitleSample style={spec.subtitle_style} rect={r.rect} frameHeight={frame.height} /> : null)} />
        </div>
      </FittedFrame>
      {controls}
      <p className="text-xs text-muted">{t("studio.stage.drawHint")}</p>
    </div>}
  </FramePicker>;
}
