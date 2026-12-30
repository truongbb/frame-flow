import { useId, useState, type FormEvent } from "react";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { usePlacementInputs } from "@/features/editor/preview/watermark-measure";
import { resolveWatermarkRect } from "@/features/editor/preview/watermark-placement";
import { rgbOf, withRgb } from "@/features/studio/colors";
import { ClampedNumber } from "@/features/studio/panels/SubtitleStyleFields";
import { useT } from "@/i18n";
import { useApi } from "@/lib/api/context";
import { isRevisionConflict } from "@/lib/api/errors";
import { createWatermarkItem, fetchWatermarkContent, updateWatermarkItem, type WatermarkLibraryItem } from "./api";
import { AnchorGrid } from "./AnchorGrid";
import { useBlobUrl, useFileUrl } from "./use-library-blob";
import {
  createPayload, EMPTY_FORM, FONT_SIZE_RANGE, formFromItem, FRAMES, libraryErrorText, MARGIN_RANGE, NAME_MAX, OUTLINE_RANGE,
  previewWatermark, updatePayload, validateForm, WIDTH_RANGE, type FormErrors, type WatermarkForm,
} from "./watermark-form";
import { WatermarkPreview } from "./WatermarkPreview";

/** A native file input styled as an outline button (same look as the preset editor's). */
const FILE_INPUT_CLASS = "block w-full min-w-0 text-sm text-muted file:mr-3 file:h-7 file:cursor-pointer file:rounded-md file:border file:border-border-strong file:bg-surface file:px-2.5 file:text-sm file:font-medium file:text-text hover:file:bg-accent-tint disabled:cursor-not-allowed disabled:opacity-50";
const CHOICE_GROUP = "grid grid-cols-2 gap-1.5";

export type EditorTarget = { mode: "create" } | { mode: "edit"; item: WatermarkLibraryItem };

/** A radio-style choice between a few labelled values. */
function Choice<V extends string>({ label, value, options, disabled, onChange }: {
  label: string; value: V; options: readonly { value: V; label: string }[]; disabled?: boolean; onChange(v: V): void;
}) {
  const labelId = useId();
  return <div className="flex flex-col gap-1.5">
    <span id={labelId} className="text-sm font-medium text-text-strong">{label}</span>
    <div role="radiogroup" aria-labelledby={labelId} className={CHOICE_GROUP}>
      {options.map((o) => <Button key={o.value} type="button" role="radio" aria-checked={o.value === value} size="sm" disabled={disabled}
        variant={o.value === value ? "default" : "outline"} onClick={() => onChange(o.value)}>{o.label}</Button>)}
    </div>
  </div>;
}

/** A 0–100 style slider with its value beside it. */
function PercentSlider({ label, value, min, max, step = 1, disabled, onValue }: {
  label: string; value: number; min: number; max: number; step?: number; disabled?: boolean; onValue(v: number): void;
}) {
  return <Field label={label}>
    <div className="flex h-7 items-center gap-2">
      <Slider min={min} max={max} step={step} value={[value]} disabled={disabled} aria-label={label} onValueChange={([v]) => onValue(v!)} />
      <output className="w-12 shrink-0 text-right text-sm text-muted tabular-nums">{value}%</output>
    </div>
  </Field>;
}

/** Create or edit one library watermark, with the two fixed-frame previews beside the fields. */
export function WatermarkLibraryEditor({ target, onClose, onSaved, onConflict }: {
  target: EditorTarget; onClose(): void; onSaved(name: string, mode: EditorTarget["mode"]): void;
  /** The item changed under the editor (REVISION_CONFLICT): the page reloads it. */
  onConflict(): void;
}) {
  const t = useT();
  const api = useApi();
  const id = useId();
  const editing = target.mode === "edit" ? target.item : null;
  const [form, setForm] = useState<WatermarkForm>(() => (editing ? formFromItem(editing) : EMPTY_FORM));
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [fontFile, setFontFile] = useState<File | null>(null);
  const [clearFont, setClearFont] = useState(false);
  const [errors, setErrors] = useState<FormErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const patch = (next: Partial<WatermarkForm>) => { setForm((f) => ({ ...f, ...next })); setFormError(null); };

  // What the previews draw: a picked file wins over the stored one.
  const pickedImage = useFileUrl(imageFile);
  const pickedFont = useFileUrl(fontFile);
  const storedImage = useBlobUrl(editing?.image_sha256 ? `${editing.id}:image:${editing.image_sha256}` : null, () => fetchWatermarkContent(api, editing!.id, "image"));
  const storedFont = useBlobUrl(editing?.font_sha256 && !clearFont ? `${editing.id}:font:${editing.font_sha256}` : null, () => fetchWatermarkContent(api, editing!.id, "font"));
  const imageSrc = form.kind === "image" ? pickedImage ?? storedImage : undefined;
  const fontSrc = form.kind === "text" ? pickedFont ?? storedFont : undefined;
  const hasImage = imageFile !== null || !!editing?.image_sha256;
  const hasStoredFont = !!editing?.font_sha256 && !clearFont && fontFile === null;

  const portrait = previewWatermark(form, `${id}-portrait`);
  const landscape = previewWatermark(form, `${id}-landscape`);
  const portraitInputs = usePlacementInputs(portrait.id);
  /** Switching to "free" keeps the watermark where the anchor puts it now (on the portrait frame). */
  function chooseMode(mode: WatermarkForm["mode"]) {
    if (mode === form.mode) return;
    if (mode === "free") {
      const { width, height } = FRAMES.portrait;
      patch({ mode, freeRect: resolveWatermarkRect(portrait, width, height, portraitInputs) });
    } else patch({ mode });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const next = validateForm(form, hasImage);
    setErrors(next);
    if (Object.keys(next).length > 0) return;
    setBusy(true); setFormError(null);
    const files = { image: form.kind === "image" ? imageFile : null, font: form.kind === "text" ? fontFile : null };
    try {
      const saved = editing
        ? await updateWatermarkItem(api, editing.id, updatePayload(form, editing.revision, fontFile === null && (clearFont || form.kind === "image")), files)
        : await createWatermarkItem(api, createPayload(form), files);
      onSaved(saved.name, target.mode);
    } catch (e) {
      if (isRevisionConflict(e)) { onConflict(); return; }
      setFormError(libraryErrorText(t, e));
      setBusy(false);
    }
  }

  const ids = { name: `${id}-name`, text: `${id}-text`, image: `${id}-image`, font: `${id}-font`, size: `${id}-size`, textColour: `${id}-colour`,
    outlineColour: `${id}-outline-colour`, outline: `${id}-outline`, fx: `${id}-fx`, fy: `${id}-fy`, fw: `${id}-fw`, fh: `${id}-fh` };
  const pct = (v: number) => Math.round(v * 1000) / 10;
  const setFree = (key: keyof WatermarkForm["freeRect"]) => (n: number) => patch({ freeRect: { ...form.freeRect, [key]: n / 100 } });
  return <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <DialogContent className="max-w-5xl overflow-y-auto max-h-dialog" onInteractOutside={(e) => e.preventDefault()}>
      <DialogHeader>
        <DialogTitle>{t(editing ? "watermarkLibrary.form.editTitle" : "watermarkLibrary.form.createTitle")}</DialogTitle>
        <DialogDescription>{t("watermarkLibrary.form.description")}</DialogDescription>
      </DialogHeader>
      <form className="grid gap-6 md:grid-cols-3" onSubmit={(e) => void submit(e)} noValidate>
        <div className="flex min-w-0 flex-col gap-4 md:col-span-2">
          <Field label={t("watermarkLibrary.form.name")} htmlFor={ids.name} error={errors.name ? t("watermarkLibrary.validation.name", { max: NAME_MAX }) : undefined}>
            <Input id={ids.name} maxLength={NAME_MAX} value={form.name} disabled={busy} aria-invalid={errors.name ? true : undefined}
              onChange={(e) => patch({ name: e.target.value })} />
          </Field>
          <Choice label={t("watermarkLibrary.form.kind")} value={form.kind} disabled={busy} onChange={(kind) => patch({ kind })}
            options={[{ value: "text", label: t("watermarkLibrary.kind.text") }, { value: "image", label: t("watermarkLibrary.kind.image") }]} />

          {form.kind === "text" ? <>
            <Field label={t("watermarkLibrary.form.text")} htmlFor={ids.text} error={errors.text ? t("watermarkLibrary.validation.text") : undefined}>
              <Input id={ids.text} value={form.text} disabled={busy} aria-invalid={errors.text ? true : undefined} onChange={(e) => patch({ text: e.target.value })} />
            </Field>
            <Field label={t("watermarkLibrary.form.font")} htmlFor={ids.font} help={t("watermarkLibrary.form.fontHelp")}>
              <input id={ids.font} type="file" accept=".ttf,.otf,font/ttf,font/otf" className={FILE_INPUT_CLASS} disabled={busy} aria-describedby={`${ids.font}-help`}
                onChange={(e) => { setFontFile(e.target.files?.[0] ?? null); setClearFont(false); e.target.value = ""; }} />
              {fontFile && <p className="truncate text-sm text-muted">{fontFile.name}</p>}
              {hasStoredFont && <div className="flex items-center justify-between gap-2 text-sm text-muted">
                <span>{t("watermarkLibrary.form.fontKept")}</span>
                <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setClearFont(true)}>{t("watermarkLibrary.form.fontClear")}</Button>
              </div>}
              {clearFont && <p className="text-sm text-muted">{t("watermarkLibrary.form.fontCleared")}</p>}
            </Field>
            <Field label={t("watermarkLibrary.form.size")} htmlFor={ids.size} help={t("watermarkLibrary.form.sizeHelp")}
              error={errors.size ? t("watermarkLibrary.validation.size", FONT_SIZE_RANGE) : undefined}>
              <ClampedNumber id={ids.size} value={form.fontSizePx} min={FONT_SIZE_RANGE.min} max={FONT_SIZE_RANGE.max} whole describedBy={`${ids.size}-help`}
                onValue={(n) => patch({ fontSizePx: n })} />
            </Field>
            <FieldPair>
              <Field label={t("watermarkLibrary.form.textColour")} htmlFor={ids.textColour}>
                <Input id={ids.textColour} type="color" className="h-7 p-0.5" value={rgbOf(form.fontColor, "#ffffff")} disabled={busy}
                  onChange={(e) => patch({ fontColor: withRgb(e.target.value, form.fontColor) })} />
              </Field>
              <Field label={t("watermarkLibrary.form.outlineColour")} htmlFor={ids.outlineColour}>
                <Input id={ids.outlineColour} type="color" className="h-7 p-0.5" value={rgbOf(form.outlineColor)} disabled={busy}
                  onChange={(e) => patch({ outlineColor: withRgb(e.target.value, form.outlineColor) })} />
              </Field>
            </FieldPair>
            <Field label={t("watermarkLibrary.form.outline")} htmlFor={ids.outline} error={errors.outline ? t("watermarkLibrary.validation.outline", OUTLINE_RANGE) : undefined}>
              <ClampedNumber id={ids.outline} value={form.outlinePx} min={OUTLINE_RANGE.min} max={OUTLINE_RANGE.max} step={0.5}
                onValue={(n) => patch({ outlinePx: n })} />
            </Field>
          </> : <Field label={t("watermarkLibrary.form.image")} htmlFor={ids.image} help={t("watermarkLibrary.form.imageHelp")}
            error={errors.image ? t("watermarkLibrary.validation.image") : undefined}>
            <input id={ids.image} type="file" accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp" className={FILE_INPUT_CLASS} disabled={busy}
              aria-describedby={`${ids.image}-help`} onChange={(e) => { setImageFile(e.target.files?.[0] ?? null); setErrors((x) => ({ ...x, image: undefined })); e.target.value = ""; }} />
            {imageFile ? <p className="truncate text-sm text-muted">{imageFile.name}</p>
              : editing?.image_sha256 ? <p className="text-sm text-muted">{t("watermarkLibrary.form.imageKept")}</p> : null}
          </Field>}

          <PercentSlider label={t("watermarkLibrary.form.opacity")} value={form.opacityPct} min={0} max={100} step={5} disabled={busy}
            onValue={(v) => patch({ opacityPct: v })} />

          <div className="flex flex-col gap-3 border-t border-border pt-4">
            <Choice label={t("watermarkLibrary.form.placement")} value={form.mode} disabled={busy} onChange={chooseMode}
              options={[{ value: "anchor", label: t("watermarkLibrary.form.modeAnchor") }, { value: "free", label: t("watermarkLibrary.form.modeFree") }]} />
            {form.mode === "anchor" ? <>
              <AnchorGrid label={t("watermarkLibrary.form.anchorGrid")} value={form.anchor} disabled={busy} onChange={(anchor) => patch({ anchor })} />
              <PercentSlider label={t("watermarkLibrary.form.marginX")} value={form.marginXPct} min={MARGIN_RANGE.min} max={MARGIN_RANGE.max} disabled={busy}
                onValue={(v) => patch({ marginXPct: v })} />
              <PercentSlider label={t("watermarkLibrary.form.marginY")} value={form.marginYPct} min={MARGIN_RANGE.min} max={MARGIN_RANGE.max} disabled={busy}
                onValue={(v) => patch({ marginYPct: v })} />
              {form.kind === "image" && <PercentSlider label={t("watermarkLibrary.form.width")} value={form.widthPct} min={WIDTH_RANGE.min} max={WIDTH_RANGE.max} disabled={busy}
                onValue={(v) => patch({ widthPct: v })} />}
            </> : <>
              <p className="text-sm text-muted">{t("watermarkLibrary.form.freeHelp")}</p>
              <FieldPair>
                <Field label={t("watermarkLibrary.form.freeX")} htmlFor={ids.fx}>
                  <ClampedNumber id={ids.fx} value={pct(form.freeRect.x)} min={0} max={100} step={0.5} onValue={setFree("x")} />
                </Field>
                <Field label={t("watermarkLibrary.form.freeY")} htmlFor={ids.fy}>
                  <ClampedNumber id={ids.fy} value={pct(form.freeRect.y)} min={0} max={100} step={0.5} onValue={setFree("y")} />
                </Field>
              </FieldPair>
              <FieldPair>
                <Field label={t("watermarkLibrary.form.freeWidth")} htmlFor={ids.fw}>
                  <ClampedNumber id={ids.fw} value={pct(form.freeRect.width)} min={1} max={100} step={0.5} onValue={setFree("width")} />
                </Field>
                <Field label={t("watermarkLibrary.form.freeHeight")} htmlFor={ids.fh}>
                  <ClampedNumber id={ids.fh} value={pct(form.freeRect.height)} min={1} max={100} step={0.5} onValue={setFree("height")} />
                </Field>
              </FieldPair>
            </>}
          </div>
        </div>

        <div className="flex min-w-0 flex-col gap-3">
          <h3 className="text-sm font-medium text-text-strong">{t("watermarkLibrary.form.previews")}</h3>
          <div className="flex items-end gap-3 md:flex-col md:items-stretch">
            <figure className="flex w-1/3 flex-col gap-1 md:mx-auto md:w-1/2">
              <WatermarkPreview watermark={portrait} frame="portrait" imageSrc={imageSrc} fontSrc={fontSrc} label={t("watermarkLibrary.form.previewPortrait")} />
              <figcaption className="text-center text-xs text-muted">{t("watermarkLibrary.form.previewPortrait")} · 1080 × 1920</figcaption>
            </figure>
            <figure className="flex min-w-0 flex-1 flex-col gap-1">
              <WatermarkPreview watermark={landscape} frame="landscape" imageSrc={imageSrc} fontSrc={fontSrc} label={t("watermarkLibrary.form.previewLandscape")} />
              <figcaption className="text-center text-xs text-muted">{t("watermarkLibrary.form.previewLandscape")} · 1920 × 1080</figcaption>
            </figure>
          </div>
          <p className="text-sm text-muted">{t("watermarkLibrary.form.previewHelp")}</p>
        </div>

        <div className="flex flex-col gap-3 md:col-span-2">
          {formError && <p role="alert" className="text-sm text-danger">{formError}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={busy} aria-busy={busy || undefined}>{busy ? t("watermarkLibrary.form.saving") : t("common.save")}</Button>
          </DialogFooter>
        </div>
      </form>
    </DialogContent>
  </Dialog>;
}
