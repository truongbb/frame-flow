import { useId, useRef, useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Icons } from "@/components/app/icons";
import { paths } from "@/app/paths";
import { useT } from "@/i18n";
import type { ApiLike } from "@/lib/api/api-like";
import type { CropPreset, Mask, Transform, Watermark } from "@/lib/api/types";
import type { components } from "@/lib/api/schema";
import { isApiError } from "@/lib/api/errors";
import { NativeSelect } from "@/components/app/NativeSelect";
import { errorMessage } from "@/i18n/engine";
import type { DraftRenderSpec } from "./model";
import { formatTimecode } from "./SubtitleTimeline";

// The overlay and framing controls of the studio's Regions panel. Each one reports a patch; the caller writes it to
// whichever draft it edits.

const CROPS: CropPreset[] = ["original", "9:16", "16:9", "1:1", "4:5", "custom"];
const FULL_FRAME = { x: 0, y: 0, width: 1, height: 1 };
const CROP_KEYS = [["x", "studio.regions.cropX"], ["y", "studio.regions.cropY"], ["width", "studio.regions.cropWidth"],
  ["height", "studio.regions.cropHeight"]] as const;

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange(v: boolean): void }) {
  const id = useId();
  return <div className="flex items-center gap-2">
    <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} />
    <label htmlFor={id} className="text-sm text-text-body">{label}</label>
  </div>;
}

/** One mask: on/off, blur or solid fill, and its timed areas. The subtitle cover is
 *  removed with its box, so it gets a note instead of Delete. */
export function MaskFields({ mask, isSubtitleCover, onChange, onRemove }: {
  mask: Mask; isSubtitleCover: boolean; onChange(patch: Partial<Mask>): void; onRemove(): void;
}) {
  const t = useT();
  const id = useId();
  const [fillError, setFillError] = useState<string | null>(null);
  return <div role="group" aria-label={t("studio.regions.mask")} className="flex flex-col gap-3">
    {!!mask.keyframes?.length && <div className="flex flex-col gap-2">
      <p className="text-sm text-muted">{t("studio.regions.timedAreas", { n: mask.keyframes.length })}</p>
      <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => onChange({ keyframes: [] })}>
        {t("studio.regions.useStatic")}
      </Button>
      <p className="text-sm text-muted">{t("studio.regions.staticHint")}</p>
    </div>}
    <Toggle label={t("studio.regions.enabled")} checked={mask.enabled} onChange={(enabled) => onChange({ enabled })} />
    <Field label={t("studio.regions.mode")} htmlFor={`${id}-mode`}>
      <NativeSelect id={`${id}-mode`} className="h-7 text-sm" value={mask.mode} onChange={(e) => onChange(e.target.value === "solid"
        ? { mode: "solid", fill_rgba: mask.fill_rgba ?? "#000000FF", blur_radius: null }
        : { mode: "blur", blur_radius: 20, fill_rgba: null })}>
        <option value="blur">{t("studio.regions.blur")}</option>
        <option value="solid">{t("studio.regions.solid")}</option>
      </NativeSelect>
    </Field>
    {mask.mode === "solid"
      ? <Field label={t("studio.regions.fill")} htmlFor={`${id}-fill`} error={fillError ?? undefined}>
        <Input id={`${id}-fill`} className="h-7" value={mask.fill_rgba ?? "#000000FF"} aria-invalid={fillError ? true : undefined}
          onChange={(e) => {
            if (!/^#[0-9A-Fa-f]{8}$/.test(e.target.value)) { setFillError(t("studio.regions.fillInvalid")); return; }
            setFillError(null);
            onChange({ fill_rgba: e.target.value });
          }} />
      </Field>
      : <Field label={t("studio.regions.blurRadius")} htmlFor={`${id}-radius`}>
        <Input id={`${id}-radius`} className="h-7" type="number" min={1} max={100} value={mask.blur_radius ?? 20}
          onChange={(e) => { const n = Number(e.target.value); if (n >= 1 && n <= 100) onChange({ blur_radius: n }); }} />
      </Field>}
    {isSubtitleCover
      ? <p className="text-sm text-muted">{t("studio.regions.coverNote")}</p>
      : <Button type="button" variant="destructive" size="sm" className="self-start" onClick={onRemove}>
        <Icons.delete aria-hidden="true" />{t("studio.regions.deleteMask")}
      </Button>}
  </div>;
}

/** One watermark: its text (or a note for an image), opacity and on/off. */
export function WatermarkFields({ watermark, disabled = false, onChange, onRemove }: {
  watermark: Watermark; disabled?: boolean; onChange(patch: Partial<Watermark>): void; onRemove(): void;
}) {
  const t = useT();
  const id = useId();
  return <div role="group" aria-label={t("studio.regions.watermark")} className="flex flex-col gap-3">
    {watermark.kind === "text"
      ? <Field label={t("studio.regions.watermarkText")} htmlFor={`${id}-text`}>
        <Input id={`${id}-text`} className="h-7" maxLength={200} value={watermark.text ?? ""} onChange={(e) => onChange({ text: e.target.value })} />
      </Field>
      : <p className="text-sm text-muted">{t("studio.regions.imageNote")}</p>}
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between text-sm">
        <span id={`${id}-opacity`} className="font-medium text-text-strong">{t("studio.regions.opacity")}</span>
        <span className="text-muted tabular-nums">{t("studio.regions.percent", { value: Math.round(watermark.opacity * 100) })}</span>
      </div>
      <Slider aria-labelledby={`${id}-opacity`} min={0} max={1} step={0.05} value={[watermark.opacity]} disabled={disabled}
        onValueChange={([opacity]) => onChange({ opacity })} />
    </div>
    <Toggle label={t("studio.regions.enabled")} checked={watermark.enabled} onChange={(enabled) => onChange({ enabled })} />
    <Button type="button" variant="destructive" size="sm" className="self-start" onClick={onRemove}>
      <Icons.delete aria-hidden="true" />{t("studio.regions.deleteWatermark")}
    </Button>
  </div>;
}

/**
 * Output shape, mirror and speed. The typed speed and the slider stay in sync; a typed
 * value out of range is kept in the field and flagged, and nothing is written. `key` coalesces speed edits in undo.
 */
export function TransformFields({ transform, durationMs = null, disabled = false, onChange }: {
  transform: Transform; durationMs?: number | null; disabled?: boolean; onChange(patch: Partial<Transform>, key?: string): void;
}) {
  const t = useT();
  const id = useId();
  const [speedInput, setSpeedInput] = useState<string | null>(null);
  const [speedError, setSpeedError] = useState<string | null>(null);
  const [cropError, setCropError] = useState<string | null>(null);
  const crop = transform.crop_rect ?? FULL_FRAME;
  const cropLabel = (c: CropPreset) =>
    c === "original" ? t("studio.regions.cropOriginal") : c === "custom" ? t("studio.regions.cropCustom") : c;
  return <div className="flex flex-col gap-4">
    <Field label={t("studio.regions.cropPreset")} htmlFor={`${id}-crop`} help={t("studio.regions.cropHint")}>
      <NativeSelect id={`${id}-crop`} className="h-7 text-sm" value={transform.crop_preset} aria-describedby={`${id}-crop-help`}
        onChange={(e) => {
          const preset = e.target.value as CropPreset;
          setCropError(null);
          onChange({ crop_preset: preset, crop_rect: preset === "custom" ? (transform.crop_rect ?? FULL_FRAME) : null });
        }}>
        {CROPS.map((c) => <option key={c} value={c}>{cropLabel(c)}</option>)}
        {!CROPS.includes(transform.crop_preset) && <option value={transform.crop_preset}>{transform.crop_preset}</option>}
      </NativeSelect>
    </Field>
    {transform.crop_preset === "custom" && <div className="flex flex-col gap-1.5">
      <FieldPair>
        {CROP_KEYS.map(([k, label]) => <Field key={k} label={t(label)} htmlFor={`${id}-crop-${k}`}>
          <Input id={`${id}-crop-${k}`} className="h-7" type="number" min={0} max={1} step={0.01} value={crop[k]}
            onChange={(e) => {
              const rect = { ...crop, [k]: Number(e.target.value) };
              const inside = rect.x >= 0 && rect.y >= 0 && rect.width > 0 && rect.height > 0 && rect.x + rect.width <= 1 && rect.y + rect.height <= 1;
              setCropError(inside ? null : t("studio.regions.cropInvalid"));
              if (inside) onChange({ crop_rect: rect });
            }} />
        </Field>)}
      </FieldPair>
      {cropError && <p role="alert" className="text-sm text-danger">{cropError}</p>}
    </div>}
    <Toggle label={t("studio.regions.mirror")} checked={transform.mirror} onChange={(mirror) => onChange({ mirror })} />
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={`${id}-speed`} className="text-sm font-medium text-text-strong">{t("studio.regions.speed")}</label>
        <span className="inline-flex items-center gap-1 text-sm text-muted">
          <Input id={`${id}-speed`} className="h-7 w-20" type="number" min={0.5} max={2} step={0.05}
            aria-label={t("studio.regions.speedMultiplier")} aria-invalid={speedError ? true : undefined} aria-describedby={`${id}-speed-help`}
            value={speedInput ?? transform.speed}
            onChange={(e) => {
              const value = e.target.value;
              setSpeedInput(value);
              const speed = Number(value);
              if (value === "" || !Number.isFinite(speed) || speed < 0.5 || speed > 2) { setSpeedError(t("studio.regions.speedInvalid")); return; }
              setSpeedError(null);
              onChange({ speed }, "transform:speed");
            }}
            onBlur={() => { if (!speedError) setSpeedInput(null); }} />
          <span aria-hidden="true">×</span>
        </span>
      </div>
      <Slider aria-label={t("studio.regions.speedSlider")} min={0.5} max={2} step={0.05} value={[transform.speed]} disabled={disabled}
        onValueChange={([speed]) => { setSpeedInput(null); setSpeedError(null); onChange({ speed }, "transform:speed"); }} />
      <p id={`${id}-speed-help`} className="text-sm text-muted">{t("studio.regions.speedHelp")}</p>
      {speedError && <p role="alert" className="text-sm text-danger">{speedError}</p>}
      <p className="text-sm text-muted tabular-nums">
        {t("studio.regions.outputDuration", { time: formatTimecode((durationMs ?? 0) / transform.speed) })}
      </p>
    </div>
  </div>;
}

/** Picks the mask or watermark to edit. */
export function OverlaySelect({ masks, watermarks, value, onChange }: {
  masks: Mask[]; watermarks: Watermark[]; value: string | null; onChange(id: string | null): void;
}) {
  const t = useT();
  const id = useId();
  return <Field label={t("studio.regions.selectedOverlay")} htmlFor={id}>
    <NativeSelect id={id} className="h-7 text-sm" value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
      <option value="">{t("studio.regions.chooseOverlay")}</option>
      {masks.map((m, i) => <option key={m.id} value={m.id}>{t("studio.regions.maskN", { n: i + 1 })}</option>)}
      {watermarks.map((w, i) => <option key={w.id} value={w.id}>{t("studio.regions.watermarkN", { n: i + 1 })}</option>)}
    </NativeSelect>
  </Field>;
}

/** Adds a blur mask over the lower part of the frame. */
export function AddMaskButton({ onAdd }: { onAdd(mask: Mask): void }) {
  const t = useT();
  return <Button type="button" variant="outline" size="sm" title={t("studio.regions.addMaskHint")} onClick={() => onAdd({
    id: crypto.randomUUID(), rect: { x: 0.1, y: 0.8, width: 0.8, height: 0.12 }, mode: "blur", fill_rgba: null, blur_radius: 20, enabled: true,
  })}><Icons.add aria-hidden="true" />{t("studio.regions.addMask")}</Button>;
}

/** Adds a text watermark, or uploads an image to the project's assets and adds it. */
export function AddWatermarkButtons({ api, projectId, onAdd }: { api: ApiLike; projectId: string; onAdd(w: Watermark): void }) {
  const t = useT();
  const file = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const upload = async (f: File) => {
    setUploading(true);
    setError(null);
    try {
      const body = new FormData();
      body.append("kind", "watermark");
      body.append("file", f);
      const a = await api.postForm<components["schemas"]["Artifact"]>(`/projects/${encodeURIComponent(projectId)}/assets`, body, { projectId });
      onAdd({ id: crypto.randomUUID(), kind: "image", image_artifact_id: a.id, rect: { x: 0.75, y: 0.05, width: 0.2, height: 0.15 }, enabled: true, opacity: 1, text: null });
    } catch (e) {
      // A known engine code is shown in the active language; unknown text is shown as received.
      setError(errorMessage(t, isApiError(e) ? e.code : undefined, e instanceof Error ? e.message : t("studio.regions.uploadFailed")));
    } finally {
      setUploading(false);
    }
  };
  return <div className="flex flex-col gap-2">
    <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" size="sm" title={t("studio.regions.addTextHint")} onClick={() => onAdd({
        id: crypto.randomUUID(), kind: "text", text: t("studio.regions.defaultText"), image_artifact_id: null,
        rect: { x: 0.7, y: 0.05, width: 0.25, height: 0.1 }, enabled: true, opacity: 1,
      })}><Icons.add aria-hidden="true" />{t("studio.regions.addText")}</Button>
      <Button type="button" variant="outline" size="sm" title={t("studio.regions.addImageHint")} disabled={uploading} aria-busy={uploading}
        onClick={() => file.current?.click()}><Icons.image aria-hidden="true" />{t("studio.regions.addImage")}</Button>
      <input ref={file} aria-label={t("studio.regions.addImageLabel")} type="file" accept="image/png,image/jpeg,image/webp" className="hidden"
        disabled={uploading} onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ""; }} />
    </div>
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
  </div>;
}

/**
 * Moves the subtitle box and its cover to where the original captions sit longest:
 * the stored region, else a fresh detection. Without caption positions it points to the Subtitles panel, where OCR runs.
 */
export function RecalculateRegion({ api, projectId, sourceId, onDetected }: {
  api: ApiLike; projectId: string; sourceId: string;
  onDetected(box: Mask["rect"], keyframes: NonNullable<Mask["keyframes"]>): void;
}) {
  const t = useT();
  const id = useId();
  const [detecting, setDetecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [needsOcr, setNeedsOcr] = useState(false);
  const recalc = async () => {
    type Region = components["schemas"]["SubtitleRegionResponse"];
    const path = `/sources/${encodeURIComponent(sourceId)}/subtitle-region`;
    setDetecting(true);
    setError(null);
    setNeedsOcr(false);
    try {
      let found: Region;
      try {
        found = await api.get<Region>(path, { projectId });
      } catch (e) {
        if (!(isApiError(e) && e.status === 404)) throw e;
        found = await api.post<Region>(`${path}/detect`, {}, { projectId });
      }
      onDetected(found.subtitle_box, found.keyframes);
    } catch (e) {
      // "No caption positions yet" is recognised from the engine's raw text; any other error shows a known engine code
      // in the active language, and unknown text as received.
      const message = e instanceof Error ? e.message : t("studio.regions.recalculateFailed");
      const ocr = isApiError(e) && (e.status === 404 || e.status === 503) && /caption positions|visible captions|OCR|ocr library/i.test(message);
      setNeedsOcr(ocr);
      setError(ocr ? t("studio.regions.needsOcr") : errorMessage(t, isApiError(e) ? e.code : undefined, message));
    } finally {
      setDetecting(false);
    }
  };
  return <div className="flex flex-col gap-2">
    <Button type="button" variant="outline" size="sm" className="self-start" disabled={detecting} aria-busy={detecting}
      title={t("studio.regions.recalculateHint")} aria-describedby={`${id}-help`} onClick={() => void recalc()}>
      <Icons.refresh aria-hidden="true" />{detecting ? t("studio.regions.recalculating") : t("studio.regions.recalculate")}
    </Button>
    <p id={`${id}-help`} className="text-sm text-muted">{t("studio.regions.recalculateHelp")}</p>
    {error && <div role="alert" className="flex flex-col gap-1 text-sm text-danger">
      <p>{error}</p>
      {needsOcr && <Link className="self-start text-accent-strong underline-offset-4 hover:underline" to={paths.source(projectId, sourceId, "subtitles")}>
        {t("studio.regions.openSubtitles")}
      </Link>}
    </div>}
  </div>;
}

/** Which original captions are hidden; shared by the studio and the preset form. */
export function CoverScopeField({ value, onChange }: { value: DraftRenderSpec["subtitle_cover"]; onChange(value: DraftRenderSpec["subtitle_cover"]): void }) {
  const t = useT();
  const id = useId();
  return <Field label={t("studio.regions.coverScope")} htmlFor={id} help={t("studio.regions.coverScopeHelp")}>
    <NativeSelect id={id} aria-describedby={`${id}-help`} value={value} onChange={(e) => onChange(e.target.value as DraftRenderSpec["subtitle_cover"])}>
      <option value="main">{t("studio.regions.coverMain")}</option>
      <option value="follow">{t("studio.regions.coverFollow")}</option>
    </NativeSelect>
  </Field>;
}
