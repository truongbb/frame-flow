import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/app/Field";
import { IconButton } from "@/components/app/IconButton";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import type { DraftRenderSpec } from "@/features/editor/model";
import { applySubtitleRegion, updateTransform, upsertMask, upsertWatermark } from "@/features/editor/model";
import {
  AddMaskButton, AddWatermarkButtons, MaskFields, OverlaySelect, RecalculateRegion, TransformFields, WatermarkFields,
} from "@/features/editor/OverlayFields";
import { AIChosenSettings } from "@/features/sources/AIChosenSettings";
import {
  boxesFromSpec, setSubtitleCover, setupErrors, subtitleCover, SUBTITLE_BOX_ID, type SetupBox, type SetupBoxKind,
} from "@/features/sources/video-setup-model";
import type { SetupStatus, SourceDetail } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import { hasPlayablePreview, specOf } from "../save-model";
import { removeBox } from "../setup-boxes";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector, useStudioSpec } from "../use-studio-spec";

/** Before processing, AI auto picks the regions itself (VideoSetupPage.tsx:178-191). */
const AI_PICKS: ReadonlySet<SetupStatus> = new Set(["downloading", "needs_setup", "ready_to_start"]);
const SELECT = "h-7 w-full rounded-md border border-border-strong bg-surface px-2 text-sm text-text-body disabled:opacity-50";

/** The Regions & masks panel: setup boxes, watermarks, masks and framing, all edited through `studio.editSpec`. */
export function RegionsPanel() {
  const detail = useStudio((s) => s.detail);
  if (!detail) return null;
  if (detail.effective_workflow_mode === "ai_auto" && AI_PICKS.has(detail.setup_status)) return <AIChosenRegions detail={detail} />;
  return <RegionsForm />;
}

function AIChosenRegions({ detail }: { detail: SourceDetail }) {
  const t = useT();
  const { studio } = useStudioContext();
  const spec = useStudioSpec();
  const localization = useStudioSelector((s) => s.localization());
  const mode = useStudio((s) => s.extraction.form?.mode ?? s.setup.draft?.extraction_mode ?? "ocr");
  // A mode change is dropped while a save, run action or video action starts (studio-store.ts).
  const busy = useStudio((s) => s.saving || s.busy || s.video.busy !== null);
  return <div className="flex flex-col gap-3">
    <p className="text-sm text-muted">{t("studio.ai.autoExplain")}</p>
    <AIChosenSettings draft={{ render_spec: spec, localization_settings: localization, extraction_mode: mode }} detail={detail} busy={busy}
      onSwitch={() => void studio.getState().changeMode("ai_review")} />
  </div>;
}

interface Selection {
  /** The mask or watermark id being edited (the subtitle box's is its cover mask). */
  overlayId: string | null;
  select(overlayId: string | null): void;
}

/**
 * The stage draws boxes into `ui.selectedBoxId` and the canvas picks layers into the editor's `overlayId`; the panel
 * edits whichever was picked last and sets both. Box ids are overlay ids, except the subtitle box, whose layer is its
 * cover mask.
 */
function useSelection(spec: DraftRenderSpec): Selection {
  const { studio, editor } = useStudioContext();
  const boxId = useStudio((s) => s.ui.selectedBoxId);
  const overlayId = useEditorState((e) => e.selection.overlayId);
  const [seen, setSeen] = useState({ boxId, overlayId, fromBox: boxId !== null });
  let fromBox = seen.fromBox;
  if (seen.boxId !== boxId || seen.overlayId !== overlayId) {
    if (boxId !== seen.boxId && boxId !== null) fromBox = true;
    else if (overlayId !== seen.overlayId && overlayId !== null) fromBox = false;
    setSeen({ boxId, overlayId, fromBox });
  }
  const cover = spec.subtitle_box_mask_id ?? null;
  const picked = fromBox ? (boxId === SUBTITLE_BOX_ID ? cover : boxId) : overlayId;
  return {
    overlayId: picked,
    select(id) {
      studio.getState().setUi({ selectedBoxId: id !== null && id === cover ? SUBTITLE_BOX_ID : id });
      editor.getState().select({ overlayId: id });
    },
  };
}

function RegionsForm() {
  const t = useT();
  const { studio, editor, api, projectId, sourceId } = useStudioContext();
  const spec = useStudioSpec();
  const selection = useSelection(spec);
  // Sliders sit outside the panel fieldset's reach (they are not form controls), so they are disabled here, in the
  // same states as the fieldset.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const blocked = useEditorState((e) => e.saving) || studioBlocked;
  const durationMs = useEditorState((e) => e.history?.present.base.duration_ms ?? null);
  const edit = (fn: Parameters<typeof specOf>[0], key?: string) => studio.getState().editSpec(specOf(fn), key);
  const boxes = boxesFromSpec(spec);
  const masks = spec.masks ?? [];
  const watermarks = spec.watermarks ?? [];
  const mask = masks.find((m) => m.id === selection.overlayId);
  const watermark = watermarks.find((w) => w.id === selection.overlayId);

  return <div className="flex flex-col gap-3">
    <Section icon={Icons.region} title={t("studio.regions.boxes")}>
      <DrawButtons kinds={["subtitle", "logo"]} />
      <BoxList boxes={boxes.filter((b) => b.kind !== "watermark")} label={t("studio.regions.boxList")} selection={selection} spec={spec} />
      <SubtitleCover spec={spec} />
      <SetupErrors spec={spec} />
    </Section>
    <Section icon={Icons.watermark} title={t("studio.regions.watermarks")}>
      <DrawButtons kinds={["watermark"]} />
      <BoxList boxes={boxes.filter((b) => b.kind === "watermark")} label={t("studio.regions.watermarkList")} selection={selection} spec={spec} />
      {watermark
        ? <WatermarkFields watermark={watermark} disabled={blocked}
          onChange={(patch) => edit((d) => upsertWatermark(d, { ...watermark, ...patch }))} onRemove={() => removeBox(studio, editor, watermark.id)} />
        : <p className="text-sm text-muted">{t("studio.regions.watermarkHint")}</p>}
      <AddWatermarkButtons api={api} projectId={projectId} onAdd={(w) => { edit((d) => upsertWatermark(d, w)); selection.select(w.id); }} />
    </Section>
    <Section icon={Icons.mask} title={t("studio.regions.masks")}>
      <AddMaskButton onAdd={(m) => { edit((d) => upsertMask(d, m)); selection.select(m.id); }} />
      <OverlaySelect masks={masks} watermarks={watermarks} value={mask || watermark ? selection.overlayId : null} onChange={selection.select} />
      {mask && <MaskFields mask={mask} isSubtitleCover={mask.id === spec.subtitle_box_mask_id}
        onChange={(patch) => edit((d) => upsertMask(d, { ...mask, ...patch }))} onRemove={() => removeBox(studio, editor, mask.id)} />}
      <RecalculateRegion api={api} projectId={projectId} sourceId={sourceId}
        onDetected={(box, keyframes) => edit((d) => applySubtitleRegion(d, box, keyframes))} />
    </Section>
    <Section icon={Icons.crop} title={t("studio.regions.framing")}>
      <TransformFields transform={spec.transform} durationMs={durationMs} disabled={blocked}
        onChange={(patch, key) => {
          edit((d) => updateTransform(d, patch), key);
          // A custom crop is set on the source frame (EditorPage's onModeChange).
          if (patch.crop_preset !== undefined) studio.getState().setUi({ stageMode: patch.crop_preset === "custom" ? "source" : "output" });
        }} />
    </Section>
  </div>;
}

const DRAW_LABEL = { subtitle: "studio.regions.drawSubtitle", logo: "studio.regions.drawLogo", watermark: "studio.regions.drawWatermark" } as const;

/** Each button picks the kind of box the stage draws next and turns on draw mode over a playable preview. */
function DrawButtons({ kinds }: { kinds: SetupBoxKind[] }) {
  const t = useT();
  const { studio } = useStudioContext();
  const kind = useStudio((s) => s.ui.boxKind);
  // The stage draws while in draw mode, and always until the preview can play (Stage.tsx).
  const drawing = useStudioSelector((s, e) => s.ui.draw !== null || !(hasPlayablePreview(e.derivedResources?.preview ?? null) && !!e.history?.present));
  return <div className="flex flex-wrap gap-2">
    {kinds.map((k) => {
      const pressed = drawing && kind === k;
      return <Button key={k} type="button" size="sm" variant={pressed ? "default" : "outline"} aria-pressed={pressed}
        onClick={() => studio.getState().setUi({ boxKind: k, draw: "boxes" })}>
        <Icons.add aria-hidden="true" />{t(DRAW_LABEL[k])}
      </Button>;
    })}
  </div>;
}

/** One row per box: select it, or remove it the way Delete on the stage does. */
function BoxList({ boxes, label, selection, spec }: { boxes: SetupBox[]; label: string; selection: Selection; spec: DraftRenderSpec }) {
  const t = useT();
  const { studio, editor } = useStudioContext();
  if (boxes.length === 0) return null;
  const cover = spec.subtitle_box_mask_id ?? null;
  const overlayOf = (box: SetupBox) => (box.id === SUBTITLE_BOX_ID ? cover ?? SUBTITLE_BOX_ID : box.id);
  const logos = boxes.filter((b) => b.kind === "logo");
  const marks = boxes.filter((b) => b.kind === "watermark");
  const name = (box: SetupBox) => {
    if (box.kind === "subtitle") return t("studio.stage.boxes.subtitle");
    if (box.kind === "logo") return t("studio.regions.logoN", { n: logos.indexOf(box) + 1 });
    const mark = (spec.watermarks ?? []).find((w) => w.id === box.id);
    return mark?.kind === "text" && mark.text
      ? t("studio.regions.watermarkNamed", { text: mark.text })
      : t("studio.regions.watermarkN", { n: marks.indexOf(box) + 1 });
  };
  return <ul aria-label={label} className="flex flex-col gap-1">
    {boxes.map((box) => {
      const selected = selection.overlayId !== null && selection.overlayId === overlayOf(box);
      const removeLabel = box.kind === "watermark"
        ? t("studio.regions.removeWatermark", { n: marks.indexOf(box) + 1 })
        : t("studio.regions.remove", { label: name(box) });
      return <li key={box.id} className="flex items-center gap-1">
        <Button type="button" size="sm" variant="ghost" aria-pressed={selected}
          className={cn("min-w-0 flex-1 justify-start truncate", selected && "bg-accent-tint text-accent-strong")}
          onClick={() => selection.select(overlayOf(box))}>{name(box)}</Button>
        <IconButton icon={Icons.delete} size="sm" label={removeLabel} onClick={() => removeBox(studio, editor, box.id)} />
      </li>;
    })}
  </ul>;
}

/** How the original subtitles under the box are hidden (VideoSetupPage.tsx:228-230). */
function SubtitleCover({ spec }: { spec: DraftRenderSpec }) {
  const t = useT();
  const id = useId();
  const { studio } = useStudioContext();
  const cover = subtitleCover(spec);
  if (!cover) return null;
  return <Field label={t("studio.regions.originalSubtitles")} htmlFor={id}>
    <select id={id} className={SELECT} value={cover.mode}
      onChange={(e) => studio.getState().editSpec((s) => setSubtitleCover(s, e.target.value as "blur" | "solid"))}>
      <option value="blur">{t("studio.regions.coverBlur")}</option>
      <option value="solid">{t("studio.regions.coverSolid")}</option>
    </select>
  </Field>;
}

function SetupErrors({ spec }: { spec: DraftRenderSpec }) {
  const t = useT();
  const mode = useStudio((s) => s.extraction.form?.mode ?? s.setup.draft?.extraction_mode ?? "ocr");
  const errors = setupErrors({ render_spec: spec, localization_settings: null, extraction_mode: mode });
  if (errors.length === 0) return null;
  return <div className="flex flex-col gap-1">{errors.map((key) => <p key={key} className="text-sm text-danger">{t(key)}</p>)}</div>;
}
