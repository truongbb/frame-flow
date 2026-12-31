import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { paths } from "@/app/paths";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Field } from "@/components/app/Field";
import { deepEqual } from "@/features/editor/model";
import { CoverScopeField } from "@/features/editor/OverlayFields";
import { FieldPair } from "@/components/app/FieldPair";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { PageHeader } from "@/components/app/PageHeader";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { translate, useLocale, useT } from "@/i18n";
import { engineText, errorMessage } from "@/i18n/engine";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { CropPreset, Mask, ModelState, Preset, PresetValue, ProviderSettingsView, SourceDetail, Watermark, WatermarkSlot } from "@/lib/api/types";
import { rectChanged } from "@/features/editor/preview/watermark-placement";
import { useResource, toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { fieldMessages } from "@/lib/field-messages";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect } from "@/lib/ui/RegionEditor";
import { useProjectStore } from "@/features/projects/project-store";
import { getSource, listSources } from "@/features/sources/api";
import { getProviderSettings, listModels } from "@/features/settings/api";
import { createPreset, deletePreset, getPreset, updatePreset, usePresetAssetUrl } from "./api";
import { GlossaryEditor, glossaryFromRows, glossaryRowErrors, rowsFromGlossary, type GlossaryRow } from "./GlossaryEditor";
import { AUTO_RUN_VALUES, autoRunLabel } from "./labels";
import { VOLUME_PREVIEW_SCOPE } from "@/features/editor/use-volume-preview";
import { PresetAssetField } from "./PresetAssetField";
import { PresetListen } from "./PresetListen";
import { PresetSubtitleStyleField } from "./PresetSubtitleStyleField";
import { PresetVoiceField } from "./PresetVoiceField";
import { PresetWatermarkSlots } from "./PresetWatermarkSlots";
import { completePresetValue, inlineSlot, newPresetValue, serverFieldErrors, setIn, validatePresetValue, valueOf } from "./preset-form";

type Draft = ReturnType<typeof completePresetValue>;
/** Short cards stacked beside a tall one; the last card grows so both columns end together. */
const STACK = "flex min-w-0 flex-col gap-4 [&>section:last-child]:flex-1";
const newId = () => crypto.randomUUID();
const CROP_OPTIONS: CropPreset[] = ["original", "9:16", "16:9", "1:1", "4:5"];
const EXTRACTION_MODES = ["embedded", "ocr", "asr", "hybrid"] as const;
const MASK_MODES = ["blur", "solid"] as const;
const WATERMARK_KINDS = ["text", "image"] as const;
const SEPARATIONS = ["off", "auto", "required"] as const;

/** A section's field errors (client and server) as one alert list under its fields. */
function SectionErrors({ errors, paths: keys }: { errors: Record<string, string[]>; paths: string[] }) {
  const messages = keys.flatMap((p) => fieldMessages(errors, p));
  if (messages.length === 0) return null;
  return <ul role="alert" className="flex flex-col gap-1 text-sm text-danger">{messages.map((m, i) => <li key={`${i}-${m}`}>{m}</li>)}</ul>;
}
function CheckboxField({ id, label, checked, onChange }: { id: string; label: string; checked: boolean; onChange(checked: boolean): void }) {
  return <div className="flex items-center gap-2">
    <Checkbox id={id} checked={checked} onCheckedChange={(c) => onChange(c === true)} />
    <label htmlFor={id} className="text-base text-text">{label}</label>
  </div>;
}
function WatermarkPreview({ presetId, wm }: { presetId: string | null; wm: Watermark }) {
  const t = useT();
  const url = usePresetAssetUrl(wm.kind === "image" ? presetId : null, wm.kind === "image" ? wm.image_artifact_id ?? null : null);
  // Opacity is data-driven, so it stays an inline style.
  if (wm.kind === "text") return <span className="pointer-events-none grid size-full place-items-center overflow-hidden text-xs text-ok" style={{ opacity: wm.opacity }}>{wm.text}</span>;
  return url ? <img src={url} alt="" className="size-full object-contain" style={{ opacity: wm.opacity }} />
    : <span className="pointer-events-none grid size-full place-items-center border border-dashed border-ok text-xs text-ok">{t("presets.fields.imageWatermark")}</span>;
}
function withMissing(options: string[], current: string | null | undefined): { value: string; label: string }[] {
  const out = options.map((o) => ({ value: o, label: o }));
  if (current && !options.includes(current)) out.unshift({ value: current, label: translate("presets.fields.notConfigured", { value: current }) });
  return out;
}

/** A loaded value the way the form sends it back, so the two compare equal until something is changed. */
function asSent(value: PresetValue): PresetValue {
  return setIn(value, "translation_profile.glossary", glossaryFromRows(rowsFromGlossary(value.translation_profile?.glossary)));
}

export function PresetEditor() {
  const { presetId = "new" } = useParams();
  const t = useT();
  const { locale } = useLocale();
  const uid = useId();
  const api = useApi();
  const generation = useGeneration();
  const navigate = useNavigate();
  const isNew = presetId === "new";
  const loaded = useResource<Preset | null>(() => (isNew ? Promise.resolve(null) : getPreset(api, presetId)), [api, presetId, generation]);
  const providers = useResource<ProviderSettingsView[] | null>(() => getProviderSettings(api).then((r) => r.providers).catch(() => null), [api, generation]);
  const models = useResource<ModelState[]>(() => listModels(api).catch(() => []), [api, generation]);

  const [draft, setDraft] = useState<Draft | null>(null);
  const [glossary, setGlossary] = useState<GlossaryRow[]>([]);
  const [revision, setRevision] = useState<number | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [serverErrors, setServerErrors] = useState<Record<string, string[]>>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [conflict, setConflict] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  // What the server holds, as this form would send it: Save is offered only while the form differs from it.
  const [savedValue, setSavedValue] = useState<PresetValue | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [regionSel, setRegionSel] = useState<string | null>(null);
  const [maskSel, setMaskSel] = useState<string | null>(null);
  const [wmSel, setWmSel] = useState<string | null>(null);

  // A preset created here keeps its draft while the route still says "new": without this the render between
  // the create and the route change re-adopted a blank draft (and dropped savedId).
  const [createdId, setCreatedId] = useState<string | null>(null);
  // Route switched to another preset (pr1 → new, pr1 → pr2): a save still in flight must not touch the new screen.
  // The one switch that keeps the screen is new → the preset just created here.
  const [routeId, setRouteId] = useState(presetId);
  const [routeGen, setRouteGen] = useState(0);
  if (presetId !== routeId) {
    const justCreated = routeId === "new" && createdId !== null && presetId === createdId;
    setRouteId(presetId);
    setCreatedId(null);
    if (!justCreated) setRouteGen((g) => g + 1);
  }
  // Adopt the loaded preset into a draft once per preset id (never overwrite an existing draft automatically).
  const key = isNew ? (createdId ?? "new") : loaded.data ? `${loaded.data.id}` : null;
  if (key && key !== loadedKey) {
    const value = loaded.data ? valueOf(loaded.data) : completePresetValue(newPresetValue());
    setLoadedKey(key);
    setDraft(value);
    setGlossary(rowsFromGlossary(value.translation_profile.glossary));
    setSavedValue(loaded.data ? asSent(value) : null);
    setRevision(loaded.data?.revision ?? null);
    setSavedId(loaded.data?.id ?? null);
  }

  // Sample frame: a source of the current project.
  const project = useProjectStore((s) => (s.status === "ready" ? s.current : null));
  const sources = useResource(() => (project ? listSources(api, project.id).then((p) => p.items) : Promise.resolve([])), [api, project?.id, generation]);
  const [sampleId, setSampleId] = useState("");
  const [sample, setSample] = useState<SourceDetail | null>(null);
  useEffect(() => {
    if (!project || !sampleId) return;
    let live = true;
    getSource(api, project.id, sampleId).then((d) => { if (live) setSample(d); }, () => { if (live) setSample(null); });
    return () => { live = false; };
  }, [api, project, sampleId]);
  const sampleDetail = sampleId && sample?.source.id === sampleId ? sample : null;

  const payload: PresetValue | null = useMemo(() => (draft ? setIn(draft, "translation_profile.glossary", glossaryFromRows(glossary)) : null), [draft, glossary]);
  // Read by save() after its awaits: which preset the screen is on.
  const currentRoute = useRef(routeGen);
  useEffect(() => { currentRoute.current = routeGen; }, [routeGen]);
  const clientErrors = useMemo(() => {
    if (!payload) return {};
    const e = validatePresetValue(payload);
    const rowErrors = glossaryRowErrors(glossary);
    if (rowErrors.length) e["translation_profile.glossary"] = rowErrors;
    return e;
    // `locale` is not read here, but the messages are translated when computed: a language switch must recompute them.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payload, glossary, locale]);
  const errors = useMemo(() => ({ ...serverErrors, ...clientErrors }), [serverErrors, clientErrors]);
  const hasClientErrors = Object.keys(clientErrors).length > 0;

  const back = { to: paths.presets, label: t("presets.editor.back") };
  if (loaded.error) return <div className="flex flex-col gap-6"><PageHeader title={t("presets.editor.title")} back={back} /><ErrorBanner error={loaded.error} onRetry={() => void loaded.reload()} /></div>;
  if (!draft || !payload) return <LoadingState label={t("presets.editor.loading")} />;

  const set = (path: string, value: unknown) => { setDraft((d) => (d ? setIn(d, path, value) : d)); };
  const ex = draft.extraction_defaults;
  const spec = draft.render_spec_defaults;
  const masks = spec.masks ?? [];
  const slots = draft.watermark_slots;
  // The preset's own watermarks are the ones drawn and edited on the region editor; library slots are only listed.
  const inlineIndexes = slots.flatMap((s, i) => (s.source === "inline" && s.inline ? [i] : []));
  const watermarks = inlineIndexes.map((i) => slots[i].inline!);
  const transform = spec.transform!;
  const audio = spec.audio!;

  const tts = providers.data?.filter((p) => p.role === "tts") ?? [];
  const voiceProvider = tts.find((p) => p.provider_id === draft.voice.provider);
  const showsReference = !!(voiceProvider?.capabilities.requires_reference || voiceProvider?.adapter === "f5_local");
  const dirty = !savedValue || !deepEqual(payload, savedValue);

  async function save() {
    if (!payload || !dirty || saving || hasClientErrors) return;
    setSaving(true); setError(null); setServerErrors({}); setConflict(null);
    const gen = currentRoute.current;
    try {
      if (savedId === null) {
        const created = await createPreset(api, payload);
        setSavedId(created.id); setRevision(created.revision); setLoadedKey(created.id); setCreatedId(created.id);
        navigate(paths.preset(created.id), { replace: true });
      } else {
        const updated = await updatePreset(api, savedId, revision!, payload);
        setRevision(updated.revision);
      }
      // The value that was sent, not the form now: an edit made while saving is still unsaved.
      if (currentRoute.current === gen) setSavedValue(payload);
      notify(t("presets.editor.savedToast", { name: payload.name }));
    } catch (e) {
      const err = toApiError(e);
      // The details are at the top of a long form; the toast is seen from anywhere in it.
      notify(t("presets.editor.notSavedToast", { reason: errorMessage(t, err.code, err.message) }), "error");
      if (err.code === "REVISION_CONFLICT") setConflict(typeof err.details?.current_revision === "number" ? err.details.current_revision : -1);
      else if (err.status === 422 && Object.keys(err.fieldErrors).length > 0) { setServerErrors(serverFieldErrors(err.fieldErrors)); setError(err); }
      else setError(err);
    } finally { setSaving(false); }
  }
  async function reloadFromServer() {
    if (!savedId) return;
    try {
      const fresh = await getPreset(api, savedId);
      const value = valueOf(fresh);
      setDraft(value); setGlossary(rowsFromGlossary(value.translation_profile.glossary)); setSavedValue(asSent(value)); setRevision(fresh.revision); setConflict(null);
    } catch (e) { setError(toApiError(e)); }
  }
  async function remove() {
    if (!savedId) return;
    setSaving(true);
    try { await deletePreset(api, savedId); notify(t("presets.editor.deletedToast", { name: savedValue?.name ?? "" })); navigate(paths.presets); }
    catch (e) { setError(toApiError(e)); setConfirmDelete(false); setSaving(false); }
  }

  const sampleFrameProps = {
    projectId: project?.id ?? null,
    thumbnailArtifactId: sampleDetail?.thumbnail_artifact_id ?? null,
    videoArtifactId: sampleDetail ? sampleDetail.proxy_artifact_id ?? sampleDetail.source_artifact_id : null,
    width: sampleDetail?.source.width ?? null, height: sampleDetail?.source.height ?? null,
  };
  const regionRects: EditableRect[] = ex.region ? [{ id: "region", rect: ex.region, label: t("presets.fields.ocrArea"), tone: "region" }] : [];
  const maskRects: EditableRect[] = masks.map((m, i) => ({ id: m.id, rect: m.rect, label: t("presets.fields.maskNumber", { n: i + 1 }), tone: "mask" }));
  const wmRects: EditableRect[] = watermarks.map((w, i) => ({ id: w.id, rect: w.rect, label: t("presets.fields.watermarkNumber", { n: i + 1 }), tone: "watermark" }));
  const selMaskIndex = masks.findIndex((m) => m.id === maskSel);
  const selWmIndex = inlineIndexes.find((i) => slots[i].inline?.id === wmSel) ?? -1;
  const outW = transform.target_width ?? sampleDetail?.source.width ?? 1920;
  const outH = transform.target_height ?? sampleDetail?.source.height ?? 1080;
  const translators = providers.data?.filter((p) => p.role === "translation") ?? [];
  const translationProvider = translators.find((p) => p.provider_id === draft.translation_profile.provider);
  const voiceOptions = voiceProvider?.capabilities.voices ?? [];
  const modelOptions = (area: "ocr" | "asr") => (models.data ?? []).filter((m) => m.area === area && m.status === "installed");

  function updateMasks(rects: EditableRect[]) {
    const byId = new Map(masks.map((m) => [m.id, m]));
    set("render_spec_defaults.masks", rects.map((r): Mask => ({ ...(byId.get(r.id) ?? { id: r.id, mode: "blur", blur_radius: 12, fill_rgba: null, enabled: true }), rect: r.rect })));
  }
  function updateWatermarks(rects: EditableRect[]) {
    const byId = new Map(watermarks.map((w) => [w.id, w]));
    const next = new Map(rects.map((r): [string, Watermark] => {
      const old = byId.get(r.id);
      // Moving or resizing the box makes it a free rect; a no-op change keeps the placement.
      const placement = old?.placement && !rectChanged(old.rect, r.rect) ? old.placement : null;
      return [r.id, { ...(old ?? { id: r.id, kind: "text", text: "", image_artifact_id: null, opacity: 1, enabled: true }), rect: r.rect, placement }];
    }));
    const kept = slots.flatMap((s): WatermarkSlot[] => {
      if (s.source !== "inline" || !s.inline) return [s];
      const w = next.get(s.inline.id);
      return w ? [{ ...s, inline: w }] : [];
    });
    const added = rects.filter((r) => !byId.has(r.id)).map((r) => inlineSlot(next.get(r.id)!));
    set("watermark_slots", [...kept, ...added]);
  }

  const percent = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 });
  const fid = (name: string) => `${uid}-${name}`;
  const selMask = selMaskIndex >= 0 ? masks[selMaskIndex] : null;
  const selWm = selWmIndex >= 0 ? watermarks[selWmIndex] : null;

  return <div className="flex flex-col gap-4">
    {/* Sticky so Save / Delete stay reachable. A sticky box stops at the padding of `main`, so it reaches over that
        padding (-top-5, pt-5, -mx-6); otherwise the form shows through above and beside it. */}
    <div data-testid="preset-editor-bar" className="sticky -top-5 z-10 -mx-6 -mt-5 border-b border-border bg-bg px-6 pt-5 pb-4">
      <PageHeader back={back} title={isNew && !savedId ? t("presets.editor.newTitle") : draft.name || t("presets.editor.title")}
        description={revision !== null ? t("presets.editor.revision", { revision }) : undefined}
        actions={<>
          {savedId && !saving && <StatusBadge tone={dirty ? "warn" : "ok"} icon={dirty ? undefined : Icons.success}>
            {t(dirty ? "common.screens.unsavedChanges" : "presets.editor.saved")}
          </StatusBadge>}
          {savedId && <Button type="button" variant="destructive" size="lg" onClick={() => setConfirmDelete(true)}>
            <Icons.delete aria-hidden="true" />{t("presets.editor.delete")}
          </Button>}
          <Button type="button" size="lg" disabled={!dirty || saving || hasClientErrors} onClick={() => void save()}>
            <Icons.save aria-hidden="true" />{saving ? t("common.screens.saving") : t("common.save")}
          </Button>
        </>} />
      {hasClientErrors && <p className="pt-2 text-right text-sm text-muted">{t("presets.editor.fixFields")}</p>}
    </div>
    {conflict !== null && <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-warn-border bg-warn-bg px-4 py-3 text-base text-text">
      <Icons.warning aria-hidden="true" className="size-4 shrink-0 text-warn" />
      <span className="min-w-0 flex-1">{t("presets.editor.conflict", { revision: conflict })}</span>
      <div className="flex gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => void reloadFromServer()}>{t("presets.editor.reload")}</Button>
        <Button type="button" variant="outline" size="sm" onClick={() => setConflict(null)}>{t("presets.editor.keepEditing")}</Button>
      </div>
    </div>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />

    <div data-testid="preset-editor-grid" className="grid gap-4 lg:grid-cols-2">
    <div className={STACK}>
    <Section icon={Icons.name} title={t("presets.sections.name")}>
      <Field label={t("presets.fields.name")} htmlFor={fid("name")}><Input id={fid("name")} maxLength={200} value={draft.name} onChange={(e) => set("name", e.target.value)} /></Field>
      <SectionErrors errors={errors} paths={["name"]} />
    </Section>
    <Section icon={Icons.autoRun} title={t("presets.sections.autoRun")}>
      <Field label={t("presets.fields.autoRun")} htmlFor={fid("auto-run")}>
        <NativeSelect id={fid("auto-run")} value={draft.auto_run_until} onChange={(e) => set("auto_run_until", e.target.value)}>
          {AUTO_RUN_VALUES.map((v) => <option key={v} value={v}>{autoRunLabel(v)}</option>)}
        </NativeSelect>
      </Field>
      <SectionErrors errors={errors} paths={["auto_run_until"]} />
    </Section>
    </div>
    <Section icon={Icons.extract} title={t("presets.sections.extraction")}>
      <Field label={t("presets.fields.mode")} htmlFor={fid("mode")}>
        <NativeSelect id={fid("mode")} value={ex.mode} onChange={(e) => set("extraction_defaults.mode", e.target.value)}>
          {EXTRACTION_MODES.map((m) => <option key={m} value={m}>{t(`presets.options.extraction.${m}`)}</option>)}
        </NativeSelect>
      </Field>
      <FieldPair>
        <Field label={t("presets.fields.sampleFps")} htmlFor={fid("fps")}><Input id={fid("fps")} type="number" min={0.5} max={5} step={0.5} value={ex.sample_fps} onChange={(e) => set("extraction_defaults.sample_fps", Number(e.target.value))} /></Field>
        <Field label={t("presets.fields.ocrMergeGap")} htmlFor={fid("gap")}><Input id={fid("gap")} type="number" min={0} step={50} value={ex.ocr_merge_gap_ms} onChange={(e) => set("extraction_defaults.ocr_merge_gap_ms", Number(e.target.value))} /></Field>
      </FieldPair>
      <FieldPair>
        <Field label={t("presets.fields.asrModel")} htmlFor={fid("asr")}>
          <NativeSelect id={fid("asr")} value={ex.asr_model_id ?? ""} onChange={(e) => set("extraction_defaults.asr_model_id", e.target.value || null)}>
            <option value="">{t("common.screens.default")}</option>{withMissing(modelOptions("asr").map((m) => m.model_id), ex.asr_model_id).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </NativeSelect>
        </Field>
        <Field label={t("presets.fields.ocrModel")} htmlFor={fid("ocr")}>
          <NativeSelect id={fid("ocr")} value={ex.ocr_model_id ?? ""} onChange={(e) => set("extraction_defaults.ocr_model_id", e.target.value || null)}>
            <option value="">{t("common.screens.default")}</option>{withMissing(modelOptions("ocr").map((m) => m.model_id), ex.ocr_model_id).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </NativeSelect>
        </Field>
      </FieldPair>
      <SectionErrors errors={errors} paths={["extraction_defaults.mode", "extraction_defaults.sample_fps", "extraction_defaults.ocr_merge_gap_ms", "extraction_defaults.asr_model_id", "extraction_defaults.ocr_model_id"]} />
    </Section>
    <Section icon={Icons.image} title={t("presets.sections.sampleFrame")}>
      {project ? <Field label={t("presets.fields.sampleFrame")} htmlFor={fid("sample")} help={t("presets.fields.sampleFrameHelp", { project: project.name })}>
        <NativeSelect id={fid("sample")} aria-describedby={`${fid("sample")}-help`} value={sampleId} onChange={(e) => setSampleId(e.target.value)}>
          <option value="">{t("presets.fields.neutralFrame")}</option>{[...(sources.data ?? [])].sort((a, b) => Number(b.source.source_status === "downloaded") - Number(a.source.source_status === "downloaded")).map((s) => <option key={s.source.id} value={s.source.id}>{s.source.title ?? s.source.source_ref}</option>)}
        </NativeSelect>
      </Field>
        : <p className="text-sm text-muted">{t("presets.fields.noProject")}</p>}
      <div className="flex flex-col gap-1">
        <h3 className="text-base font-semibold text-text-strong">{t("presets.fields.ocrAreaOptional")}</h3>
        <p className="text-sm text-muted">{t("presets.fields.ocrAreaHelp")}</p>
      </div>
      <FramePicker {...sampleFrameProps}>{(frame) => <RegionEditor label={t("presets.fields.ocrArea")} frame={frame} rects={regionRects} selectedId={regionSel} onSelect={setRegionSel}
        onChange={(r) => set("extraction_defaults.region", r[0]?.rect ?? null)} maxRects={1} createId={() => "region"} />}</FramePicker>
      {ex.region && <div><Button type="button" variant="outline" size="sm" onClick={() => set("extraction_defaults.region", null)}><Icons.close aria-hidden="true" />{t("presets.fields.clearRegion")}</Button></div>}
      <SectionErrors errors={errors} paths={["extraction_defaults.region"]} />
    </Section>
    <Section icon={Icons.region} title={t("presets.sections.masks")}>
      <CoverScopeField value={spec.subtitle_cover ?? "main"} onChange={(v) => set("render_spec_defaults.subtitle_cover", v)} />
      <p className="text-sm text-muted">{t("presets.fields.masksHelp")}</p>
      <FramePicker {...sampleFrameProps}>{(frame) => <RegionEditor label={t("presets.fields.mask")} frame={frame} rects={maskRects} selectedId={maskSel} onSelect={setMaskSel} onChange={updateMasks} maxRects={8} createId={newId} />}</FramePicker>
      {selMask && <>
        <FieldPair>
          <Field label={t("presets.fields.maskMode")} htmlFor={fid("mask-mode")}>
            <NativeSelect id={fid("mask-mode")} value={selMask.mode} onChange={(e) => {
              const mode = e.target.value as Mask["mode"];
              set(`render_spec_defaults.masks.${selMaskIndex}`, { ...selMask, mode, blur_radius: mode === "blur" ? selMask.blur_radius ?? 12 : null, fill_rgba: mode === "solid" ? selMask.fill_rgba ?? "#000000FF" : null });
            }}>{MASK_MODES.map((m) => <option key={m} value={m}>{t(`presets.options.mask.${m}`)}</option>)}</NativeSelect>
          </Field>
          {selMask.mode === "blur" && <Field label={t("presets.fields.blurRadius")} htmlFor={fid("blur")}>
            <Input id={fid("blur")} type="number" min={1} max={100} value={selMask.blur_radius ?? 12} onChange={(e) => set(`render_spec_defaults.masks.${selMaskIndex}.blur_radius`, Number(e.target.value))} />
          </Field>}
          {selMask.mode === "solid" && <Field label={t("presets.fields.fillColor")} htmlFor={fid("fill")} help={t("presets.fields.fillColorHelp")}>
            <Input id={fid("fill")} aria-describedby={`${fid("fill")}-help`} value={selMask.fill_rgba ?? ""} onChange={(e) => set(`render_spec_defaults.masks.${selMaskIndex}.fill_rgba`, e.target.value.toUpperCase())} />
          </Field>}
        </FieldPair>
        <CheckboxField id={fid("mask-enabled")} label={t("presets.fields.enabled")} checked={selMask.enabled} onChange={(c) => set(`render_spec_defaults.masks.${selMaskIndex}.enabled`, c)} />
      </>}
      <SectionErrors errors={errors} paths={["render_spec_defaults.masks"]} />
    </Section>
    <Section icon={Icons.watermark} title={t("presets.sections.watermarks")}>
      <PresetWatermarkSlots presetId={savedId} slots={slots} onChange={(next) => set("watermark_slots", next)} selectedId={wmSel} onSelect={setWmSel} />
      <p className="text-sm text-muted">{t("presets.fields.watermarksHelp", { width: outW, height: outH })}</p>
      <RegionEditor label={t("presets.fields.watermark")} frame={{ src: null, kind: "image", width: outW, height: outH }} rects={wmRects} selectedId={wmSel} onSelect={setWmSel}
        onChange={updateWatermarks} maxRects={8} createId={newId} renderRect={(r) => { const wm = watermarks.find((w) => w.id === r.id); return wm ? <WatermarkPreview presetId={savedId} wm={wm} /> : null; }} />
      {selWm && <>
        <FieldPair>
          <Field label={t("presets.fields.watermarkType")} htmlFor={fid("wm-kind")}>
            <NativeSelect id={fid("wm-kind")} value={selWm.kind} onChange={(e) => {
              const kind = e.target.value as Watermark["kind"];
              set(`watermark_slots.${selWmIndex}.inline`, { ...selWm, kind, text: kind === "text" ? selWm.text ?? "" : null, image_artifact_id: kind === "image" ? selWm.image_artifact_id ?? null : null });
            }}>{WATERMARK_KINDS.map((k) => <option key={k} value={k}>{t(`presets.options.watermark.${k}`)}</option>)}</NativeSelect>
          </Field>
          <Field label={t("presets.fields.opacity")} htmlFor={fid("wm-opacity")}>
            <Input id={fid("wm-opacity")} type="number" min={0} max={1} step={0.05} value={selWm.opacity} onChange={(e) => set(`watermark_slots.${selWmIndex}.inline.opacity`, Number(e.target.value))} />
          </Field>
        </FieldPair>
        {selWm.kind === "text" && <Field label={t("presets.fields.text")} htmlFor={fid("wm-text")}>
          <Input id={fid("wm-text")} value={selWm.text ?? ""} onChange={(e) => set(`watermark_slots.${selWmIndex}.inline.text`, e.target.value)} />
        </Field>}
        {selWm.kind === "image" && <PresetAssetField presetId={savedId} kind="watermark" label={t("presets.fields.image")} assetId={selWm.image_artifact_id}
          onUploaded={(assetId) => set(`watermark_slots.${selWmIndex}.inline.image_artifact_id`, assetId)} />}
      </>}
      <SectionErrors errors={errors} paths={["render_spec_defaults.watermarks", "watermark_slots"]} />
    </Section>
    <div className={STACK}>
    <Section icon={Icons.textStyle} title={t("presets.sections.subtitleFont")}>
      <PresetSubtitleStyleField value={draft.subtitle_style_id} onChange={(id) => set("subtitle_style_id", id)} style={spec.subtitle_style}
        onPosition={(field, value) => set(`render_spec_defaults.subtitle_style.${field}`, value)} />
      {/* A library style brings its own font; the preset's own font file only counts while there is none. */}
      {!draft.subtitle_style_id && <PresetAssetField presetId={savedId} kind="font" label={t("presets.fields.fontFile")} assetId={spec.subtitle_style?.font_artifact_id} onUploaded={(assetId) => set("render_spec_defaults.subtitle_style.font_artifact_id", assetId)} />}
      <SectionErrors errors={errors} paths={["render_spec_defaults.subtitle_style", "subtitle_style_id"]} />
    </Section>
    <Section icon={Icons.crop} title={t("presets.sections.crop")}>
      <Field label={t("presets.fields.crop")} htmlFor={fid("crop")}>
        <NativeSelect id={fid("crop")} value={transform.crop_preset} onChange={(e) => set("render_spec_defaults.transform.crop_preset", e.target.value)}>
          {[...CROP_OPTIONS, ...(transform.crop_preset === "custom" ? ["custom" as const] : [])].map((c) => <option key={c} value={c}>{c === "original" ? t("presets.options.crop.original") : c === "custom" ? t("presets.options.crop.custom") : c}</option>)}
        </NativeSelect>
      </Field>
      <SectionErrors errors={errors} paths={["render_spec_defaults.transform"]} />
    </Section>
    <Section icon={Icons.volume} title={t("presets.sections.audio")}>
      <p className="text-sm text-muted">{t(audio.music_mode === "original" ? "studio.audio.mixHelpOriginal" : audio.music_mode === "background_only" ? "studio.audio.mixHelpBackground" : "studio.audio.mixHelpBackgroundVocals")}</p>
      <div {...VOLUME_PREVIEW_SCOPE} className="flex flex-col gap-3">
      <FieldPair>
        <Field label={t(audio.music_mode === "original" ? "presets.fields.originalVolume" : "studio.audio.backgroundVolume")}>
          <div className="flex items-center gap-3">
            <Slider min={0} max={2} step={0.05} value={[audio.original_volume]} aria-label={t(audio.music_mode === "original" ? "presets.fields.originalVolume" : "studio.audio.backgroundVolume")} onValueChange={([v]) => set("render_spec_defaults.audio.original_volume", v)} />
            <output className="w-12 shrink-0 text-right text-sm text-muted tabular-nums">{percent.format(audio.original_volume)}</output>
          </div>
        </Field>
        <Field label={t("presets.fields.voiceVolume")}>
          <div className="flex items-center gap-3">
            <Slider min={0} max={2} step={0.05} value={[audio.voice_volume]} aria-label={t("presets.fields.voiceVolume")} onValueChange={([v]) => set("render_spec_defaults.audio.voice_volume", v)} />
            <output className="w-12 shrink-0 text-right text-sm text-muted tabular-nums">{percent.format(audio.voice_volume)}</output>
          </div>
        </Field>
      </FieldPair>
      {audio.music_mode === "background_plus_vocals" && <Field label={t("studio.audio.originalVocalsVolume")}>
        <div className="flex items-center gap-3">
          <Slider min={0} max={1} step={0.05} value={[audio.vocals_volume]} aria-label={t("studio.audio.originalVocalsVolume")} onValueChange={([v]) => set("render_spec_defaults.audio.vocals_volume", v)} />
          <output className="w-12 shrink-0 text-right text-sm text-muted tabular-nums">{percent.format(audio.vocals_volume)}</output>
        </div>
      </Field>}
      </div>
      <PresetListen referenceVoiceId={draft.voice.reference_asset_id} voiceVolume={audio.voice_volume} />
      <SectionErrors errors={errors} paths={["render_spec_defaults.audio"]} />
    </Section>
    </div>
    <Section icon={Icons.voice} title={t("presets.sections.voice")}>
      {providers.data === null && <p className="text-sm text-muted">{t("presets.fields.providersUnavailable")}</p>}
      <Field label={t("presets.fields.ttsProvider")} htmlFor={fid("tts")}>
        <NativeSelect id={fid("tts")} value={draft.voice.provider} onChange={(e) => set("voice.provider", e.target.value)}>
          {withMissing(tts.map((p) => p.provider_id), draft.voice.provider).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </NativeSelect>
      </Field>
      <FieldPair>
        <Field label={t("presets.fields.ttsModel")} htmlFor={fid("tts-model")}>
          <Input id={fid("tts-model")} value={draft.voice.model} placeholder={voiceProvider?.capabilities.default_model ?? ""} onChange={(e) => set("voice.model", e.target.value)} />
        </Field>
        <Field label={t("presets.fields.voice")} htmlFor={fid("voice")}>
          <NativeSelect id={fid("voice")} value={draft.voice.voice_id} onChange={(e) => set("voice.voice_id", e.target.value)}>
            {draft.voice.voice_id && !voiceOptions.some((v) => v.voice_id === draft.voice.voice_id) && <option value={draft.voice.voice_id}>{t("presets.fields.notConfigured", { value: draft.voice.voice_id })}</option>}
            {voiceOptions.map((v) => <option key={v.voice_id} value={v.voice_id}>{engineText(t, v.label)}</option>)}
          </NativeSelect>
        </Field>
      </FieldPair>
      {showsReference && <PresetVoiceField key={routeGen} value={draft.voice.reference_asset_id} onChange={(voiceId) => set("voice.reference_asset_id", voiceId)} />}
      <SectionErrors errors={errors} paths={["voice"]} />
    </Section>
    <div className={STACK}>
    <Section icon={Icons.translate} title={t("presets.sections.translation")}>
      <FieldPair>
        <Field label={t("presets.fields.translationProvider")} htmlFor={fid("translator")}>
          <NativeSelect id={fid("translator")} value={draft.translation_profile.provider} onChange={(e) => set("translation_profile.provider", e.target.value)}>
            {withMissing(translators.map((p) => p.provider_id), draft.translation_profile.provider).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </NativeSelect>
        </Field>
        <Field label={t("presets.fields.translationModel")} htmlFor={fid("translation-model")}>
          <Input id={fid("translation-model")} value={draft.translation_profile.model} placeholder={translationProvider?.capabilities.default_model ?? ""} onChange={(e) => set("translation_profile.model", e.target.value)} />
        </Field>
      </FieldPair>
      <h3 className="inline-flex items-center gap-1.5 text-base font-semibold text-text-strong"><Icons.glossary aria-hidden="true" className="size-4 text-muted" />{t("presets.glossary.title")}</h3>
      <GlossaryEditor rows={glossary} onChange={setGlossary} />
      <SectionErrors errors={errors} paths={["translation_profile"]} />
    </Section>
    <Section icon={Icons.fitting} title={t("presets.sections.fitting")}>
      <Field label={t("presets.fields.maxSpeed")} htmlFor={fid("speed")}>
        <Input id={fid("speed")} type="number" min={1} max={1.5} step={0.05} value={draft.fitting.max_speed} onChange={(e) => set("fitting.max_speed", Number(e.target.value))} />
      </Field>
      <CheckboxField id={fid("borrow")} label={t("presets.fields.borrowGap")} checked={draft.fitting.allow_gap_borrow} onChange={(c) => set("fitting.allow_gap_borrow", c)} />
      <CheckboxField id={fid("shorten")} label={t("presets.fields.autoShorten")} checked={draft.fitting.auto_shorten} onChange={(c) => set("fitting.auto_shorten", c)} />
      <SectionErrors errors={errors} paths={["fitting"]} />
    </Section>
    <Section icon={Icons.separation} title={t("presets.sections.separation")}>
      <Field label={t("presets.fields.separation")} htmlFor={fid("separation")}>
        <NativeSelect id={fid("separation")} value={draft.separation} onChange={(e) => set("separation", e.target.value)}>
          {SEPARATIONS.map((v) => <option key={v} value={v}>{t(`presets.options.separation.${v}`)}</option>)}
        </NativeSelect>
      </Field>
      <SectionErrors errors={errors} paths={["separation"]} />
    </Section>
    </div>
    </div>
    <SectionErrors errors={serverErrors} paths={["body"]} />

    <ConfirmDialog open={confirmDelete} title={t("presets.editor.delete")} message={t("presets.editor.deleteMessage")} confirmLabel={t("presets.editor.delete")}
      pending={saving} onCancel={() => setConfirmDelete(false)} onConfirm={() => void remove()} />
  </div>;
}
