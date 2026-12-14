import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { CropPreset, Mask, ModelState, Preset, PresetValue, ProviderSettingsView, SourceDetail, Watermark } from "@/lib/api/types";
import { useResource, toApiError } from "@/lib/use-resource";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { FieldErrors, fieldMessages } from "@/lib/ui/FieldErrors";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect } from "@/lib/ui/RegionEditor";
import { useProjectStore } from "@/features/projects/project-store";
import { getSource, listSources } from "@/features/sources/api";
import { getProviderSettings, listModels } from "@/features/settings/api";
import { createPreset, deletePreset, getPreset, updatePreset, usePresetAssetUrl } from "./api";
import { GlossaryEditor, glossaryFromRows, glossaryRowErrors, rowsFromGlossary, type GlossaryRow } from "./GlossaryEditor";
import { AUTO_RUN_LABEL } from "./labels";
import { PresetAssetField } from "./PresetAssetField";
import { completePresetValue, newPresetValue, serverFieldErrors, setIn, validatePresetValue, valueOf } from "./preset-form";

type Draft = ReturnType<typeof completePresetValue>;
const newId = () => crypto.randomUUID();
const CROP_OPTIONS: CropPreset[] = ["original", "9:16", "16:9", "1:1", "4:5"];

function Section({ title, children, errors, path }: { title: string; children: ReactNode; errors?: Record<string, string[]>; path?: string | string[] }) {
  const id = useId();
  const list = path === undefined ? [] : Array.isArray(path) ? path : [path];
  return <section className="editor-section" aria-labelledby={id}>
    <h2 id={id}>{title}</h2>
    {children}
    {errors && list.map((p) => <FieldErrors key={p} errors={errors} path={p} />)}
  </section>;
}
function Field({ label, children, hint }: { label: string; children: (id: string) => ReactNode; hint?: string }) {
  const id = useId();
  return <div className="field"><label className="form-label" htmlFor={id}>{label}</label>{children(id)}{hint && <p className="field-help">{hint}</p>}</div>;
}
function WatermarkPreview({ presetId, wm }: { presetId: string | null; wm: Watermark }) {
  const url = usePresetAssetUrl(wm.kind === "image" ? presetId : null, wm.kind === "image" ? wm.image_artifact_id ?? null : null);
  if (wm.kind === "text") return <span className="wm-text" style={{ opacity: wm.opacity }}>{wm.text}</span>;
  return url ? <img src={url} alt="" style={{ opacity: wm.opacity }} /> : <span className="wm-outline">Image watermark</span>;
}
function withMissing(options: string[], current: string | null | undefined): { value: string; label: string }[] {
  const out = options.map((o) => ({ value: o, label: o }));
  if (current && !options.includes(current)) out.unshift({ value: current, label: `${current} (not configured)` });
  return out;
}

export function PresetEditor() {
  const { presetId = "new" } = useParams();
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
  const [saved, setSaved] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [regionSel, setRegionSel] = useState<string | null>(null);
  const [maskSel, setMaskSel] = useState<string | null>(null);
  const [wmSel, setWmSel] = useState<string | null>(null);

  // Adopt the loaded preset into a draft once per preset id (never overwrite an existing draft automatically).
  const key = isNew ? "new" : loaded.data ? `${loaded.data.id}` : null;
  if (key && key !== loadedKey) {
    const value = loaded.data ? valueOf(loaded.data) : completePresetValue(newPresetValue());
    setLoadedKey(key);
    setDraft(value);
    setGlossary(rowsFromGlossary(value.translation_profile.glossary));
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
  const clientErrors = useMemo(() => {
    if (!payload) return {};
    const e = validatePresetValue(payload);
    const rowErrors = glossaryRowErrors(glossary);
    if (rowErrors.length) e["translation_profile.glossary"] = rowErrors;
    return e;
  }, [payload, glossary]);
  const errors = useMemo(() => ({ ...serverErrors, ...clientErrors }), [serverErrors, clientErrors]);
  const hasClientErrors = Object.keys(clientErrors).length > 0;

  if (loaded.error) return <><BackLink /><ErrorBanner error={loaded.error} onRetry={() => void loaded.reload()} /></>;
  if (!draft || !payload) return <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Loading preset…</h3></div>;

  const set = (path: string, value: unknown) => { setSaved(false); setDraft((d) => (d ? setIn(d, path, value) : d)); };
  const ex = draft.extraction_defaults;
  const spec = draft.render_spec_defaults;
  const masks = spec.masks ?? [];
  const watermarks = spec.watermarks ?? [];
  const transform = spec.transform!;
  const audio = spec.audio!;

  async function save() {
    if (!payload || saving || hasClientErrors) return;
    setSaving(true); setError(null); setServerErrors({}); setConflict(null); setSaved(false);
    try {
      if (savedId === null) {
        const created = await createPreset(api, payload);
        setSavedId(created.id); setRevision(created.revision); setLoadedKey(created.id);
        navigate(paths.preset(created.id), { replace: true });
      } else {
        const updated = await updatePreset(api, savedId, revision!, payload);
        setRevision(updated.revision);
      }
      setSaved(true);
    } catch (e) {
      const err = toApiError(e);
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
      setDraft(value); setGlossary(rowsFromGlossary(value.translation_profile.glossary)); setRevision(fresh.revision); setConflict(null);
    } catch (e) { setError(toApiError(e)); }
  }
  async function remove() {
    if (!savedId) return;
    setSaving(true);
    try { await deletePreset(api, savedId); navigate(paths.presets); }
    catch (e) { setError(toApiError(e)); setConfirmDelete(false); setSaving(false); }
  }

  const sampleFrameProps = {
    projectId: project?.id ?? null,
    thumbnailArtifactId: sampleDetail?.thumbnail_artifact_id ?? null,
    videoArtifactId: sampleDetail ? sampleDetail.proxy_artifact_id ?? sampleDetail.source_artifact_id : null,
    width: sampleDetail?.source.width ?? null, height: sampleDetail?.source.height ?? null,
  };
  const regionRects: EditableRect[] = ex.region ? [{ id: "region", rect: ex.region, label: "Subtitle region", tone: "region" }] : [];
  const maskRects: EditableRect[] = masks.map((m, i) => ({ id: m.id, rect: m.rect, label: `Mask ${i + 1}`, tone: "mask" }));
  const wmRects: EditableRect[] = watermarks.map((w, i) => ({ id: w.id, rect: w.rect, label: `Watermark ${i + 1}`, tone: "watermark" }));
  const selMaskIndex = masks.findIndex((m) => m.id === maskSel);
  const selWmIndex = watermarks.findIndex((w) => w.id === wmSel);
  const outW = transform.target_width ?? sampleDetail?.source.width ?? 1920;
  const outH = transform.target_height ?? sampleDetail?.source.height ?? 1080;
  const tts = providers.data?.filter((p) => p.role === "tts") ?? [];
  const translators = providers.data?.filter((p) => p.role === "translation") ?? [];
  const voiceProvider = tts.find((p) => p.provider_id === draft.voice.provider);
  const translationProvider = translators.find((p) => p.provider_id === draft.translation_profile.provider);
  const voiceOptions = voiceProvider?.capabilities.voices ?? [];
  const modelOptions = (area: "ocr" | "asr") => (models.data ?? []).filter((m) => m.area === area && m.status === "installed");

  function updateMasks(rects: EditableRect[]) {
    const byId = new Map(masks.map((m) => [m.id, m]));
    set("render_spec_defaults.masks", rects.map((r): Mask => ({ ...(byId.get(r.id) ?? { id: r.id, mode: "blur", blur_radius: 12, fill_rgba: null, enabled: true }), rect: r.rect })));
  }
  function updateWatermarks(rects: EditableRect[]) {
    const byId = new Map(watermarks.map((w) => [w.id, w]));
    set("render_spec_defaults.watermarks", rects.map((r): Watermark => ({ ...(byId.get(r.id) ?? { id: r.id, kind: "text", text: "", image_artifact_id: null, opacity: 1, enabled: true }), rect: r.rect })));
  }

  return <div className="editor-page">
    <BackLink />
    <div className="page-heading">
      <div><div className="eyebrow">PRESET</div><h1>{isNew && !savedId ? "New preset" : draft.name || "Preset"}</h1>{revision !== null && <p>Revision {revision}</p>}</div>
      <div className="heading-actions">
        {savedId && <button type="button" className="button secondary" onClick={() => setConfirmDelete(true)}>Delete preset</button>}
        <button type="button" className="button primary" disabled={saving || hasClientErrors} onClick={() => void save()}>{saving ? "Saving…" : "Save"}</button>
      </div>
    </div>
    {conflict !== null && <div className="warn-banner" role="alert">
      <span>This preset was changed elsewhere (now revision {conflict}).</span>
      <div className="error-actions"><button type="button" className="button secondary" onClick={() => void reloadFromServer()}>Reload</button>
        <button type="button" className="button secondary" onClick={() => setConflict(null)}>Keep editing</button></div>
    </div>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {hasClientErrors && <p className="form-note">Fix the highlighted fields to save.</p>}
    {saved && <p className="form-note ok" role="status">Saved</p>}

    <Section title="Name" errors={errors} path="name">
      <Field label="Name">{(id) => <input id={id} className="form-input" maxLength={200} value={draft.name} onChange={(e) => set("name", e.target.value)} />}</Field>
    </Section>

    <Section title="Extraction" errors={errors} path={["extraction_defaults.mode", "extraction_defaults.sample_fps", "extraction_defaults.ocr_merge_gap_ms", "extraction_defaults.asr_model_id", "extraction_defaults.ocr_model_id"]}>
      <div className="field-grid">
        <Field label="Mode">{(id) => <select id={id} className="form-input" value={ex.mode} onChange={(e) => set("extraction_defaults.mode", e.target.value)}>
          <option value="embedded">Embedded subtitles</option><option value="ocr">On-screen text (OCR)</option><option value="asr">Speech (ASR)</option><option value="hybrid">OCR + speech</option></select>}</Field>
        <Field label="Sample FPS">{(id) => <input id={id} className="form-input" type="number" min={0.5} max={5} step={0.5} value={ex.sample_fps} onChange={(e) => set("extraction_defaults.sample_fps", Number(e.target.value))} />}</Field>
        <Field label="OCR merge gap (ms)">{(id) => <input id={id} className="form-input" type="number" min={0} step={50} value={ex.ocr_merge_gap_ms} onChange={(e) => set("extraction_defaults.ocr_merge_gap_ms", Number(e.target.value))} />}</Field>
        <Field label="ASR model">{(id) => <select id={id} className="form-input" value={ex.asr_model_id ?? ""} onChange={(e) => set("extraction_defaults.asr_model_id", e.target.value || null)}>
          <option value="">Default</option>{withMissing(modelOptions("asr").map((m) => m.model_id), ex.asr_model_id).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>}</Field>
        <Field label="OCR model">{(id) => <select id={id} className="form-input" value={ex.ocr_model_id ?? ""} onChange={(e) => set("extraction_defaults.ocr_model_id", e.target.value || null)}>
          <option value="">Default</option>{withMissing(modelOptions("ocr").map((m) => m.model_id), ex.ocr_model_id).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>}</Field>
      </div>
    </Section>

    <Section title="Sample frame">
      {project ? <Field label="Sample frame" hint={`Videos from ${project.name}`}>{(id) => <select id={id} className="form-input" value={sampleId} onChange={(e) => setSampleId(e.target.value)}>
        <option value="">Neutral frame</option>{[...(sources.data ?? [])].sort((a, b) => Number(b.source.source_status === "downloaded") - Number(a.source.source_status === "downloaded")).map((s) => <option key={s.source.id} value={s.source.id}>{s.source.title ?? s.source.source_ref}</option>)}</select>}</Field>
        : <p className="field-help">Open a project to place regions on one of its videos. A neutral frame is used for now.</p>}
      <h3 className="subheading">Subtitle region (optional)</h3>
      <p className="field-help">Boxes are best drawn on each video in its Video setup. A region here only pre-fills videos whose layout matches.</p>
      <FramePicker {...sampleFrameProps}>{(frame) => <RegionEditor label="Subtitle region" frame={frame} rects={regionRects} selectedId={regionSel} onSelect={setRegionSel}
        onChange={(r) => set("extraction_defaults.region", r[0]?.rect ?? null)} maxRects={1} createId={() => "region"} />}</FramePicker>
      {ex.region && <button type="button" className="text-link" onClick={() => set("extraction_defaults.region", null)}>Clear region</button>}
      <FieldErrors errors={errors} path="extraction_defaults.region" />
    </Section>

    <Section title="Masks" errors={errors} path="render_spec_defaults.masks">
      <p className="field-help">Drag on the frame to cover burned-in text or logos (up to 8).</p>
      <FramePicker {...sampleFrameProps}>{(frame) => <RegionEditor label="Mask" frame={frame} rects={maskRects} selectedId={maskSel} onSelect={setMaskSel} onChange={updateMasks} maxRects={8} createId={newId} />}</FramePicker>
      {selMaskIndex >= 0 && <div className="field-grid">
        <Field label="Mask mode">{(id) => <select id={id} className="form-input" value={masks[selMaskIndex].mode} onChange={(e) => {
          const mode = e.target.value as Mask["mode"];
          set(`render_spec_defaults.masks.${selMaskIndex}`, { ...masks[selMaskIndex], mode, blur_radius: mode === "blur" ? masks[selMaskIndex].blur_radius ?? 12 : null, fill_rgba: mode === "solid" ? masks[selMaskIndex].fill_rgba ?? "#000000FF" : null });
        }}><option value="blur">Blur</option><option value="solid">Solid color</option></select>}</Field>
        {masks[selMaskIndex].mode === "blur" && <Field label="Blur radius">{(id) => <input id={id} className="form-input" type="number" min={1} max={100} value={masks[selMaskIndex].blur_radius ?? 12} onChange={(e) => set(`render_spec_defaults.masks.${selMaskIndex}.blur_radius`, Number(e.target.value))} />}</Field>}
        {masks[selMaskIndex].mode === "solid" && <Field label="Fill color" hint="RGBA hex, e.g. #000000FF">{(id) => <input id={id} className="form-input" value={masks[selMaskIndex].fill_rgba ?? ""} onChange={(e) => set(`render_spec_defaults.masks.${selMaskIndex}.fill_rgba`, e.target.value.toUpperCase())} />}</Field>}
        <label className="check-row"><input type="checkbox" checked={masks[selMaskIndex].enabled} onChange={(e) => set(`render_spec_defaults.masks.${selMaskIndex}.enabled`, e.target.checked)} />Enabled</label>
      </div>}
    </Section>

    <Section title="Watermarks" errors={errors} path="render_spec_defaults.watermarks">
      <p className="field-help">Placed on the output frame ({outW} × {outH}).</p>
      <RegionEditor label="Watermark" frame={{ src: null, kind: "image", width: outW, height: outH }} rects={wmRects} selectedId={wmSel} onSelect={setWmSel}
        onChange={updateWatermarks} maxRects={8} createId={newId} renderRect={(r) => { const wm = watermarks.find((w) => w.id === r.id); return wm ? <WatermarkPreview presetId={savedId} wm={wm} /> : null; }} />
      {selWmIndex >= 0 && <div className="field-grid">
        <Field label="Watermark type">{(id) => <select id={id} className="form-input" value={watermarks[selWmIndex].kind} onChange={(e) => {
          const kind = e.target.value as Watermark["kind"];
          set(`render_spec_defaults.watermarks.${selWmIndex}`, { ...watermarks[selWmIndex], kind, text: kind === "text" ? watermarks[selWmIndex].text ?? "" : null, image_artifact_id: kind === "image" ? watermarks[selWmIndex].image_artifact_id ?? null : null });
        }}><option value="text">Text</option><option value="image">Image</option></select>}</Field>
        {watermarks[selWmIndex].kind === "text" && <Field label="Text">{(id) => <input id={id} className="form-input" value={watermarks[selWmIndex].text ?? ""} onChange={(e) => set(`render_spec_defaults.watermarks.${selWmIndex}.text`, e.target.value)} />}</Field>}
        {watermarks[selWmIndex].kind === "image" && <PresetAssetField presetId={savedId} kind="watermark" label="Image" assetId={watermarks[selWmIndex].image_artifact_id}
          onUploaded={(assetId) => set(`render_spec_defaults.watermarks.${selWmIndex}.image_artifact_id`, assetId)} />}
        <Field label="Opacity">{(id) => <input id={id} className="form-input" type="number" min={0} max={1} step={0.05} value={watermarks[selWmIndex].opacity} onChange={(e) => set(`render_spec_defaults.watermarks.${selWmIndex}.opacity`, Number(e.target.value))} />}</Field>
      </div>}
    </Section>

    <Section title="Subtitle font" errors={errors} path="render_spec_defaults.subtitle_style">
      <PresetAssetField presetId={savedId} kind="font" label="Font file" assetId={spec.subtitle_style?.font_artifact_id} onUploaded={(assetId) => set("render_spec_defaults.subtitle_style.font_artifact_id", assetId)} />
    </Section>

    <Section title="Crop" errors={errors} path="render_spec_defaults.transform">
      <Field label="Crop">{(id) => <select id={id} className="form-input" value={transform.crop_preset} onChange={(e) => set("render_spec_defaults.transform.crop_preset", e.target.value)}>
        {[...CROP_OPTIONS, ...(transform.crop_preset === "custom" ? ["custom" as const] : [])].map((c) => <option key={c} value={c}>{c === "original" ? "Original" : c === "custom" ? "Custom" : c}</option>)}</select>}</Field>
    </Section>

    <Section title="Audio" errors={errors} path="render_spec_defaults.audio">
      <p className="field-help">Set the original soundtrack and the Vietnamese voice independently.</p>
      <div className="field-grid">
        <Field label="Original audio volume">{(id) => <div className="range-row"><input id={id} type="range" min={0} max={2} step={0.05} value={audio.original_volume} onChange={(e) => set("render_spec_defaults.audio.original_volume", Number(e.target.value))} /><output htmlFor={id}>{Math.round(audio.original_volume * 100)}%</output></div>}</Field>
        <Field label="Vietnamese voice volume">{(id) => <div className="range-row"><input id={id} type="range" min={0} max={2} step={0.05} value={audio.voice_volume} onChange={(e) => set("render_spec_defaults.audio.voice_volume", Number(e.target.value))} /><output htmlFor={id}>{Math.round(audio.voice_volume * 100)}%</output></div>}</Field>
      </div>
    </Section>

    <Section title="Voice" errors={errors} path="voice">
      {providers.data === null && <p className="field-help">Provider settings are not available from the engine yet; saved values are kept.</p>}
      <div className="field-grid">
        <Field label="TTS provider">{(id) => <select id={id} className="form-input" value={draft.voice.provider} onChange={(e) => set("voice.provider", e.target.value)}>
          {withMissing(tts.map((p) => p.provider_id), draft.voice.provider).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>}</Field>
        <Field label="TTS model">{(id) => <input id={id} className="form-input" value={draft.voice.model} placeholder={voiceProvider?.capabilities.default_model ?? ""} onChange={(e) => set("voice.model", e.target.value)} />}</Field>
        <Field label="Voice">{(id) => <select id={id} className="form-input" value={draft.voice.voice_id} onChange={(e) => set("voice.voice_id", e.target.value)}>
          {draft.voice.voice_id && !voiceOptions.some((v) => v.voice_id === draft.voice.voice_id) && <option value={draft.voice.voice_id}>{draft.voice.voice_id} (not configured)</option>}
          {voiceOptions.map((v) => <option key={v.voice_id} value={v.voice_id}>{v.label}</option>)}</select>}</Field>
      </div>
      {(voiceProvider?.capabilities.requires_reference || voiceProvider?.adapter === "f5_local") && <>
        <PresetAssetField presetId={savedId} kind="voice_reference" label="Reference audio" assetId={draft.voice.reference_asset_id} onUploaded={(id) => set("voice.reference_asset_id", id || null)} />
        <FieldErrors errors={errors} path="voice.reference_asset_id" />
      </>}
    </Section>

    <Section title="Translation" errors={errors} path="translation_profile">
      <div className="field-grid">
        <Field label="Translation provider">{(id) => <select id={id} className="form-input" value={draft.translation_profile.provider} onChange={(e) => set("translation_profile.provider", e.target.value)}>
          {withMissing(translators.map((p) => p.provider_id), draft.translation_profile.provider).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>}</Field>
        <Field label="Translation model">{(id) => <input id={id} className="form-input" value={draft.translation_profile.model} placeholder={translationProvider?.capabilities.default_model ?? ""} onChange={(e) => set("translation_profile.model", e.target.value)} />}</Field>
      </div>
      <h3 className="subheading">Glossary</h3>
      <GlossaryEditor rows={glossary} onChange={(rows) => { setSaved(false); setGlossary(rows); }} />
    </Section>

    <Section title="Fitting" errors={errors} path="fitting">
      <div className="field-grid">
        <Field label="Max speed">{(id) => <input id={id} className="form-input" type="number" min={1} max={1.5} step={0.05} value={draft.fitting.max_speed} onChange={(e) => set("fitting.max_speed", Number(e.target.value))} />}</Field>
        <label className="check-row"><input type="checkbox" checked={draft.fitting.allow_gap_borrow} onChange={(e) => set("fitting.allow_gap_borrow", e.target.checked)} />Borrow gap</label>
        <label className="check-row"><input type="checkbox" checked={draft.fitting.auto_shorten} onChange={(e) => set("fitting.auto_shorten", e.target.checked)} />Auto-shorten</label>
      </div>
    </Section>

    <Section title="Separation" errors={errors} path="separation">
      <Field label="Separation">{(id) => <select id={id} className="form-input" value={draft.separation} onChange={(e) => set("separation", e.target.value)}>
        <option value="off">Off</option><option value="auto">Auto</option><option value="required">Required</option></select>}</Field>
    </Section>

    <Section title="Run automatically until" errors={errors} path="auto_run_until">
      <Field label="Run automatically until">{(id) => <select id={id} className="form-input" value={draft.auto_run_until} onChange={(e) => set("auto_run_until", e.target.value)}>
        {(Object.keys(AUTO_RUN_LABEL) as (keyof typeof AUTO_RUN_LABEL)[]).map((k) => <option key={k} value={k}>{AUTO_RUN_LABEL[k]}</option>)}</select>}</Field>
    </Section>
    {fieldMessages(serverErrors, "body").length > 0 && <FieldErrors errors={serverErrors} path="body" />}

    {confirmDelete && <ConfirmDialog title="Delete preset" message="Delete this preset? Batches that already used it keep their own copy." confirmLabel="Delete preset"
      pending={saving} onCancel={() => setConfirmDelete(false)} onConfirm={() => void remove()} />}
  </div>;
}

function BackLink() { return <Link className="text-link back-button" to={paths.presets}>← All presets</Link>; }
