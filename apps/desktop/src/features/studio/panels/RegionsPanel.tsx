import { useId, useState } from "react";
import { notify } from "@/lib/ui/notifications";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/app/Field";
import { IconButton } from "@/components/app/IconButton";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Switch } from "@/components/ui/switch";
import { useT } from "@/i18n";
import type { DraftRenderSpec } from "@/features/editor/model";
import { applySubtitleRegion, updateTransform, upsertMask, upsertWatermark } from "@/features/editor/model";
import {
  AddMaskButton, AddWatermarkButtons, CoverScopeField, MaskFields, OverlaySelect, RecalculateRegion, TransformFields, WatermarkFields,
} from "@/features/editor/OverlayFields";
import {
  boxesFromSpec, setSubtitleCover, setupErrors, subtitleCover, REGION_BOX_PREFIX, SUBTITLE_BOX_ID, type SetupBox, type SetupBoxKind,
} from "@/features/sources/video-setup-model";
import { cn } from "@/lib/utils";
import { hasPlayablePreview, specOf } from "../save-model";
import { drawnWatermarkRect, outputSize, removeBox, selectBox, selectLayer } from "../setup-boxes";
import { usePlacementVersion } from "@/features/editor/preview/watermark-measure";
import { LibraryNameDialog, LibraryPickerDialog } from "../LibraryPickerDialog";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector, useStudioSpec } from "../use-studio-spec";

/** The Regions & masks panel: setup boxes, watermarks, masks and framing, all edited through `studio.editSpec`.
 *  The AI keeps what is set here, before or after it ran. */
export function RegionsPanel() {
  const detail = useStudio((s) => s.detail);
  if (!detail) return null;
  return <RegionsForm />;
}

function RegionsForm() {
  const t = useT();
  const ctx = useStudioContext();
  const { studio, api, projectId, sourceId } = ctx;
  const spec = useStudioSpec();
  // The selected box, kept in step with the canvas's selected layer by selectBox/selectLayer (setup-boxes.ts).
  const selectedBoxId = useStudio((s) => s.ui.selectedBoxId);
  const selectedRegion = spec.subtitle_regions.find((r) => `${REGION_BOX_PREFIX}${r.id}` === selectedBoxId);
  const layerId = selectedRegion?.mask_id ?? (selectedBoxId === SUBTITLE_BOX_ID ? spec.subtitle_box_mask_id ?? null : selectedBoxId);
  // Sliders sit outside the panel fieldset's reach (they are not form controls), so they are disabled here, in the
  // same states as the fieldset.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const blocked = useEditorState((e) => e.saving) || studioBlocked;
  const durationMs = useEditorState((e) => e.history?.present.base.duration_ms ?? null);
  const positionMs = useStudio((s) => s.ui.currentMs);
  const edit = (fn: Parameters<typeof specOf>[0], key?: string) => studio.getState().editSpec(specOf(fn), key);
  const boxes = boxesFromSpec(spec);
  const masks = spec.masks ?? [];
  const watermarks = spec.watermarks ?? [];
  const mask = masks.find((m) => m.id === layerId);
  const watermark = watermarks.find((w) => w.id === layerId);
  const [libraryDialog, setLibraryDialog] = useState<"pick" | "save" | null>(null);
  const fontAssets = useEditorState((e) => e.history?.present.base.assets ?? []);
  const source = useStudio((s) => s.detail?.source);
  // A placed watermark's fields show where it is drawn; that moves when its text or image is measured.
  usePlacementVersion();
  const resolvedRect = watermark ? drawnWatermarkRect(watermark, outputSize(spec, source)) : undefined;

  return <div className="flex flex-col gap-3">
    <Section icon={Icons.region} title={t("studio.regions.boxes")}>
      {spec.subtitle_regions?.length ? <div className="flex flex-col gap-1" aria-label={t("studio.regions.captionRegions")}>
        <p className="text-xs text-muted">{t("studio.regions.captionRegionsHint")}</p>
        <div className="flex items-center gap-4 px-2 text-xs text-muted" aria-hidden="true">
          <span className="flex-1">{t("studio.regions.captionRegions")}</span>
          <span className="w-11 text-center">{t("studio.regions.captionRegionShowColumn")}</span>
          <span className="w-11 text-center">{t("studio.regions.captionRegionVoiceColumn")}</span>
        </div>
        {spec.subtitle_regions.map((region, index) => <div key={region.id} className="flex items-center gap-4 rounded border border-border px-2 py-1 text-sm">
          <Button type="button" size="sm" variant="ghost" className="flex-1 justify-start" aria-pressed={selectedBoxId === `${REGION_BOX_PREFIX}${region.id}`}
            title={t("studio.regions.captionRegionSelect")}
            onClick={() => selectBox(ctx, `${REGION_BOX_PREFIX}${region.id}`)}>
            {`${index + 1}. ${t(region.kind === "label" ? "studio.regions.captionRegionLabel" : "studio.regions.captionRegionDialogue")}`}
          </Button>
          <span className="flex w-11 justify-center"><Switch checked={region.enabled} disabled={blocked} aria-label={`${t("studio.regions.captionRegionEnabled")} ${region.id}`} onCheckedChange={(enabled) =>
            edit((d) => ({ ...d, render_spec: { ...d.render_spec, subtitle_regions: d.render_spec.subtitle_regions.map((r) => r.id === region.id ? { ...r, enabled } : r) } }))} /></span>
          {/* A character name card is translated on screen but never spoken. */}
          <span className="flex w-11 justify-center" title={region.kind === "label" ? t("studio.regions.captionRegionNameNoVoice") : undefined}><Switch checked={region.kind !== "label" && region.voice}
            disabled={blocked || !region.enabled || region.kind === "label"} aria-label={`${t("studio.regions.captionRegionVoice")} ${region.id}`} onCheckedChange={(voice) =>
            edit((d) => ({ ...d, render_spec: { ...d.render_spec, subtitle_regions: d.render_spec.subtitle_regions.map((r) => r.id === region.id ? { ...r, voice } : r) } }))} /></span>
        </div>)}
      </div> : null}
      <DrawButtons kinds={["subtitle", "logo"]} />
      <BoxList boxes={boxes.filter((b) => b.kind !== "watermark" && !b.id.startsWith(REGION_BOX_PREFIX))} label={t("studio.regions.boxList")} selectedBoxId={selectedBoxId} spec={spec} />
      <SubtitleCover spec={spec} />
      <SetupErrors spec={spec} />
    </Section>
    <Section icon={Icons.watermark} title={t("studio.regions.watermarks")}>
      <DrawButtons kinds={["watermark"]} />
      <BoxList boxes={boxes.filter((b) => b.kind === "watermark")} label={t("studio.regions.watermarkList")} selectedBoxId={selectedBoxId} spec={spec} />
      {watermark
        ? <WatermarkFields key={watermark.id} watermark={watermark} resolvedRect={resolvedRect} disabled={blocked} api={api} projectId={projectId}
          fonts={fontAssets.filter((asset) => asset.kind === "font").map((asset) => ({ id: asset.artifact_id, name: asset.file_name }))}
          onChange={(patch) => edit((d) => {
            const current = d.render_spec.watermarks.find((w) => w.id === watermark.id);
            return current ? upsertWatermark(d, { ...current, ...patch }) : d;
          })} onRemove={() => removeBox(ctx, watermark.id)} />
        : <p className="text-sm text-muted">{t("studio.regions.watermarkHint")}</p>}
      <AddWatermarkButtons api={api} projectId={projectId} onAdd={(w) => { edit((d) => upsertWatermark(d, w)); selectBox(ctx, w.id); }} />
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="outline" disabled={blocked} onClick={() => setLibraryDialog("pick")}>{t("studioLibrary.fromLibrary")}</Button>
        {watermark && <Button type="button" size="sm" variant="outline" disabled={blocked} onClick={() => setLibraryDialog("save")}>{t("studioLibrary.saveToLibrary")}</Button>}
      </div>
      {libraryDialog === "pick" && <LibraryPickerDialog kind="watermark" onClose={() => setLibraryDialog(null)}
        onPick={(id) => studio.getState().addLibraryWatermark(id)} />}
      {libraryDialog === "save" && watermark && <LibraryNameDialog kind="watermark" onClose={() => setLibraryDialog(null)}
        onSave={async (name) => { await studio.getState().saveWatermarkToLibrary(watermark.id, name); notify(t("studioLibrary.saved", { name })); }} />}
    </Section>
    <Section icon={Icons.mask} title={t("studio.regions.masks")}>
      <AddMaskButton onAdd={(m) => { edit((d) => upsertMask(d, m)); selectBox(ctx, m.id); }} />
      <OverlaySelect masks={masks} watermarks={watermarks} value={mask || watermark ? layerId : null}
        onChange={(id) => selectLayer(ctx, id)} />
      {mask && <MaskFields key={mask.id} mask={mask} isSubtitleCover={mask.id === spec.subtitle_box_mask_id}
        onChange={(patch) => edit((d) => upsertMask(d, { ...mask, ...patch }))} onRemove={() => removeBox(ctx, mask.id)} />}
      <RecalculateRegion api={api} projectId={projectId} sourceId={sourceId}
        onDetected={(box, keyframes) => edit((d) => applySubtitleRegion(d, box, keyframes))} />
    </Section>
    <Section icon={Icons.crop} title={t("studio.regions.framing")}>
      <TransformFields transform={spec.transform} durationMs={durationMs} positionMs={positionMs} disabled={blocked}
        onChange={(patch, key) => {
          edit((d) => updateTransform(d, patch), key);
          // A custom crop is set on the source frame.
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
function BoxList({ boxes, label, selectedBoxId, spec }: { boxes: SetupBox[]; label: string; selectedBoxId: string | null; spec: DraftRenderSpec }) {
  const t = useT();
  const ctx = useStudioContext();
  if (boxes.length === 0) return null;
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
      const selected = box.id === selectedBoxId;
      const removeLabel = box.kind === "watermark"
        ? t("studio.regions.removeWatermark", { n: marks.indexOf(box) + 1 })
        : t("studio.regions.remove", { label: name(box) });
      return <li key={box.id} className="flex items-center gap-1">
        <Button type="button" size="sm" variant="ghost" aria-pressed={selected}
          className={cn("min-w-0 flex-1 justify-start truncate", selected && "bg-accent-tint text-accent-strong")}
          onClick={() => selectBox(ctx, box.id)}>{name(box)}</Button>
        <IconButton icon={Icons.delete} variant="destructive" size="sm" label={removeLabel} onClick={() => removeBox(ctx, box.id)} />
      </li>;
    })}
  </ul>;
}

/** How the original subtitles under the box are hidden. */
function SubtitleCover({ spec }: { spec: DraftRenderSpec }) {
  const t = useT();
  const id = useId();
  const { studio } = useStudioContext();
  const cover = subtitleCover(spec);
  if (!cover) return null;
  return <><Field label={t("studio.regions.originalSubtitles")} htmlFor={id}>
    <NativeSelect id={id} className="h-7 text-sm" value={cover.mode}
      onChange={(e) => studio.getState().editSpec((s) => setSubtitleCover(s, e.target.value as "blur" | "solid"))}>
      <option value="blur">{t("studio.regions.coverBlur")}</option>
      <option value="solid">{t("studio.regions.coverSolid")}</option>
    </NativeSelect>
  </Field>
  <CoverScopeField value={spec.subtitle_cover} onChange={(subtitle_cover) => studio.getState().editSpec((s) => ({ ...s, subtitle_cover }))} /></>;
}

function SetupErrors({ spec }: { spec: DraftRenderSpec }) {
  const t = useT();
  const mode = useStudio((s) => s.extraction.form?.mode ?? s.setup.draft?.extraction_mode ?? "ocr");
  const errors = setupErrors({ render_spec: spec, localization_settings: null, extraction_mode: mode });
  if (errors.length === 0) return null;
  return <div className="flex flex-col gap-1">{errors.map((key) => <p key={key} className="text-sm text-danger">{t(key)}</p>)}</div>;
}
