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
import type { CropPreset, Mask, NormalizedRect, Transform, Watermark } from "@/lib/api/types";
import { rectChanged } from "./preview/watermark-placement";
import type { components } from "@/lib/api/schema";
import { isApiError } from "@/lib/api/errors";
import { NativeSelect } from "@/components/app/NativeSelect";
import { errorMessage } from "@/i18n/engine";
import { MIN_TRIM_MS, trimWindow, type DraftRenderSpec } from "./model";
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

/** Keeps a partially typed number editable; only valid values reach the draft. */
function WatermarkNumber({ id, value, min, max, step, placeholder, allowAuto = false, onValue }: {
  id: string; value: number | null; min: number; max: number; step: number; placeholder?: string;
  allowAuto?: boolean; onValue(value: number | null): void;
}) {
  const [text, setText] = useState<string | null>(null);
  return <Input id={id} className="h-7" type="number" min={min} max={max} step={step} placeholder={placeholder}
    value={text ?? value ?? ""} onBlur={() => setText(null)}
    onChange={(e) => {
      const raw = e.target.value;
      setText(raw);
      if (raw === "") { if (allowAuto) onValue(null); return; }
      const n = Number(raw);
      if (Number.isFinite(n) && n >= min && n <= max && (step !== 1 || Number.isInteger(n))) onValue(n);
    }} />;
}

/**
 * One watermark: its text (or a note for an image), opacity, style and on/off. `resolvedRect` is where the watermark
 * really is (its placement resolved); the size fields show it, and a typed size that differs from it frees the
 * watermark from its placement. Without it the stored rect is shown.
 */
export function WatermarkFields({ watermark, resolvedRect, disabled = false, api, projectId, fonts = [], onChange, onRemove }: {
  watermark: Watermark; resolvedRect?: NormalizedRect; disabled?: boolean; api?: ApiLike; projectId?: string;
  fonts?: { id: string; name: string }[];
  onChange(patch: Partial<Watermark>): void; onRemove(): void;
}) {
  const t = useT();
  const id = useId();
  const shown = resolvedRect ?? watermark.rect;
  const fontFile = useRef<HTMLInputElement>(null);
  const [uploadingFont, setUploadingFont] = useState(false);
  const [fontError, setFontError] = useState<string | null>(null);
  const [importedFonts, setImportedFonts] = useState<{ id: string; name: string }[]>([]);
  const choices = new Map([...fonts, ...importedFonts].map((font) => [font.id, font.name]));
  if (watermark.font_artifact_id && !choices.has(watermark.font_artifact_id)) choices.set(watermark.font_artifact_id, t("studio.regions.watermarkCustomFont"));
  const uploadFont = async (file: File) => {
    if (!api || !projectId) return;
    setUploadingFont(true);
    setFontError(null);
    try {
      const body = new FormData();
      body.append("kind", "font");
      body.append("file", file);
      const asset = await api.postForm<components["schemas"]["Artifact"]>(`/projects/${encodeURIComponent(projectId)}/assets`, body, { projectId });
      setImportedFonts((fonts) => [...fonts.filter((f) => f.id !== asset.id), { id: asset.id, name: file.name }]);
      onChange({ font_artifact_id: asset.id });
    } catch (e) {
      setFontError(errorMessage(t, isApiError(e) ? e.code : undefined, e instanceof Error ? e.message : t("studio.regions.uploadFailed")));
    } finally {
      setUploadingFont(false);
    }
  };
  return <div role="group" aria-label={t("studio.regions.watermark")} className="flex flex-col gap-3">
    {watermark.kind === "text"
      ? <Field label={t("studio.regions.watermarkText")} htmlFor={`${id}-text`}>
        <Input id={`${id}-text`} className="h-7" maxLength={200} value={watermark.text ?? ""} onChange={(e) => onChange({ text: e.target.value })} />
      </Field>
      : <p className="text-sm text-muted">{t("studio.regions.imageNote")}</p>}
    {watermark.kind === "text" && <>
      <Field label={t("studio.regions.watermarkFont")} htmlFor={`${id}-font`}>
        <div className="flex gap-2">
          <NativeSelect id={`${id}-font`} className="h-7 min-w-0 flex-1 text-sm" value={watermark.font_artifact_id ?? ""}
            disabled={disabled || uploadingFont} onChange={(e) => onChange({ font_artifact_id: e.target.value || null })}>
            <option value="">{t("studio.regions.watermarkDefaultFont")}</option>
            {[...choices].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </NativeSelect>
          {api && projectId && <Button type="button" variant="outline" size="sm" disabled={disabled || uploadingFont}
            aria-busy={uploadingFont} onClick={() => fontFile.current?.click()}>{t("studio.regions.watermarkUploadFont")}</Button>}
        </div>
        <input ref={fontFile} type="file" accept=".ttf,.otf,.ttc" aria-label={t("studio.regions.watermarkUploadFont")} className="hidden"
          disabled={disabled || uploadingFont} onChange={(e) => { const file = e.target.files?.[0]; if (file) void uploadFont(file); e.target.value = ""; }} />
        {fontError && <p role="alert" className="text-sm text-danger">{fontError}</p>}
      </Field>
      <FieldPair>
        <Field label={t("studio.regions.watermarkSize")} htmlFor={`${id}-size`}>
          <WatermarkNumber id={`${id}-size`} min={8} max={200} step={1} allowAuto
            placeholder={t("studio.regions.watermarkAutoSize")} value={watermark.font_size_px ?? null}
            onValue={(font_size_px) => onChange({ font_size_px })} />
        </Field>
        <Field label={t("studio.regions.watermarkColor")} htmlFor={`${id}-color`}>
          <Input id={`${id}-color`} type="color" className="h-7 p-0.5" value={(watermark.font_color ?? "#FFFFFFFF").slice(0, 7)}
            onChange={(e) => onChange({ font_color: `${e.target.value.toUpperCase()}FF` })} />
        </Field>
      </FieldPair>
    </>}
    <FieldPair>
      {(["width", "height"] as const).map((edge) => <Field key={edge} label={edge === "width" ? t("studio.regions.watermarkWidth") : t("studio.regions.watermarkHeight")} htmlFor={`${id}-${edge}`}>
        <WatermarkNumber id={`${id}-${edge}`} min={1} max={100} step={0.5} value={Math.round(shown[edge] * 10000) / 100}
          onValue={(percent) => {
            if (percent === null) return;
            const value = percent / 100;
            const rect = { ...shown, [edge]: Math.round(Math.min(value, 1 - shown[edge === "width" ? "x" : "y"]) * 1e6) / 1e6 };
            if (!watermark.placement) { onChange({ rect }); return; }
            // A placed watermark follows its anchor until the typed size really differs from the resolved one.
            if (rectChanged(shown, rect)) onChange({ rect, placement: null });
          }} />
      </Field>)}
    </FieldPair>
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

/** A multiplier edited as a number or with a slider. A number outside the range is reported and not written. */
function FactorField({ id, label, inputLabel, sliderLabel, help, invalid, min, max, value, disabled, onChange }: {
  id: string; label: string; inputLabel: string; sliderLabel: string; help: string; invalid: string;
  min: number; max: number; value: number; disabled: boolean; onChange(value: number): void;
}) {
  const [input, setInput] = useState<string | null>(null);
  const [error, setError] = useState(false);
  return <div className="flex flex-col gap-1.5">
    <div className="flex items-center justify-between gap-2">
      <label htmlFor={id} className="text-sm font-medium text-text-strong">{label}</label>
      <span className="inline-flex items-center gap-1 text-sm text-muted">
        <Input id={id} className="h-7 w-20" type="number" min={min} max={max} step={0.05}
          aria-label={inputLabel} aria-invalid={error ? true : undefined} aria-describedby={`${id}-help`}
          value={input ?? value}
          onChange={(e) => {
            const text = e.target.value;
            setInput(text);
            const next = Number(text);
            const ok = text !== "" && Number.isFinite(next) && next >= min && next <= max;
            setError(!ok);
            if (ok) onChange(next);
          }}
          onBlur={() => { if (!error) setInput(null); }} />
        <span aria-hidden="true">×</span>
      </span>
    </div>
    <Slider aria-label={sliderLabel} min={min} max={max} step={0.05} value={[value]} disabled={disabled}
      onValueChange={([next]) => { setInput(null); setError(false); onChange(next); }} />
    <p id={`${id}-help`} className="text-sm text-muted">{help}</p>
    {error && <p role="alert" className="text-sm text-danger">{invalid}</p>}
  </div>;
}

/** Cuts the start and the end off: typed in seconds, or taken from where the video is now. */
function TrimFields({ transform, durationMs, positionMs, onChange }: {
  transform: Transform; durationMs: number | null; positionMs: number | null; onChange(patch: Partial<Transform>, key?: string): void;
}) {
  const t = useT();
  const id = useId();
  const [input, setInput] = useState<{ start: string | null; end: string | null }>({ start: null, end: null });
  const [error, setError] = useState(false);
  const total = durationMs ?? 0;
  const { startMs, endMs } = trimWindow(transform, total);
  const write = (start: number, end: number) => {
    const ok = Number.isFinite(start) && Number.isFinite(end) && start >= 0 && end <= total && end - start >= MIN_TRIM_MS;
    setError(!ok);
    // An end at the video's own end is no trim, so the video stays whole when its file is replaced by a longer one.
    if (ok) onChange({ trim_start_ms: start, trim_end_ms: end >= total ? null : end }, "transform:trim");
    return ok;
  };
  const seconds = (ms: number) => String(Math.round(ms / 10) / 100);
  // The shown end is rounded to 10 ms, so the full length typed back in may be a little past the real one.
  const parse = (text: string) => {
    const ms = text.trim() === "" ? NaN : Math.round(Number(text) * 1000);
    return ms > total && ms <= total + 10 ? total : ms;
  };
  const trimmed = startMs > 0 || endMs < total;
  const row = (edge: "start" | "end", value: number, label: string, useLabel: string, set: (ms: number) => boolean) =>
    <Field label={label} htmlFor={`${id}-${edge}`}>
      <div className="flex items-center gap-2">
        <Input id={`${id}-${edge}`} className="h-7 w-24" type="number" min={0} max={total / 1000} step={0.1} disabled={total <= 0}
          aria-invalid={error && input[edge] !== null ? true : undefined} aria-describedby={`${id}-help`}
          value={input[edge] ?? seconds(value)}
          onChange={(e) => { setInput({ start: null, end: null, [edge]: e.target.value }); set(parse(e.target.value)); }}
          onBlur={() => { if (!error) setInput({ start: null, end: null }); }} />
        <Button type="button" variant="outline" size="sm" aria-label={useLabel} disabled={total <= 0 || positionMs === null}
          onClick={() => { setInput({ start: null, end: null }); set(Math.round(Math.min(positionMs ?? 0, total))); }}>
          {t("studio.regions.trimUsePosition")}
        </Button>
      </div>
    </Field>;
  return <div role="group" aria-labelledby={`${id}-title`} className="flex flex-col gap-2">
    <p id={`${id}-title`} className="text-sm font-medium text-text-strong">{t("studio.regions.trim")}</p>
    {row("start", startMs, t("studio.regions.trimStart"), t("studio.regions.trimStartHere"), (ms) => write(ms, endMs))}
    {row("end", endMs, t("studio.regions.trimEnd"), t("studio.regions.trimEndHere"), (ms) => write(startMs, ms))}
    <p id={`${id}-help`} className="text-sm text-muted">{t("studio.regions.trimHelp")}</p>
    {error && <p role="alert" className="text-sm text-danger">{t("studio.regions.trimInvalid")}</p>}
    {trimmed && <Button type="button" variant="outline" size="sm" className="self-start"
      onClick={() => { setInput({ start: null, end: null }); setError(false); onChange({ trim_start_ms: 0, trim_end_ms: null }); }}>
      {t("studio.regions.trimReset")}
    </Button>}
  </div>;
}

/**
 * Output shape, mirror and speed. The typed speed and the slider stay in sync; a typed
 * value out of range is kept in the field and flagged, and nothing is written. `key` coalesces speed edits in undo.
 */
export function TransformFields({ transform, durationMs = null, positionMs = null, disabled = false, onChange }: {
  transform: Transform; durationMs?: number | null;
  /** Where the video is now, for the trim. */
  positionMs?: number | null; disabled?: boolean; onChange(patch: Partial<Transform>, key?: string): void;
}) {
  const t = useT();
  const id = useId();
  const [cropError, setCropError] = useState<string | null>(null);
  const crop = transform.crop_rect ?? FULL_FRAME;
  const kept = trimWindow(transform, durationMs ?? 0);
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
    <FactorField id={`${id}-zoom`} label={t("studio.regions.zoom")} inputLabel={t("studio.regions.zoomMultiplier")} sliderLabel={t("studio.regions.zoomSlider")}
      help={t("studio.regions.zoomHelp")} invalid={t("studio.regions.zoomInvalid")} min={0.25} max={4} value={transform.zoom} disabled={disabled}
      onChange={(zoom) => onChange({ zoom }, "transform:zoom")} />
    <FactorField id={`${id}-speed`} label={t("studio.regions.speed")} inputLabel={t("studio.regions.speedMultiplier")} sliderLabel={t("studio.regions.speedSlider")}
      help={t("studio.regions.speedHelp")} invalid={t("studio.regions.speedInvalid")} min={0.5} max={2} value={transform.speed} disabled={disabled}
      onChange={(speed) => onChange({ speed }, "transform:speed")} />
    <TrimFields transform={transform} durationMs={durationMs} positionMs={positionMs} onChange={onChange} />
    <p className="text-sm text-muted tabular-nums">
      {t("studio.regions.outputDuration", { time: formatTimecode((kept.endMs - kept.startMs) / transform.speed) })}
    </p>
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
        font_size_px: 48, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2,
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
