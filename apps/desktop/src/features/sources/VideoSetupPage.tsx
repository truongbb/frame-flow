import { useId, useRef, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type {
  CropPreset, EditorState, ExtractionMode, LocalizationSettings, MusicMode, Preset, ProviderSettingsView, RenderSpecValue,
  SourceDetail, SubtitleStyle,
} from "@/lib/api/types";
import { useMediaUrl } from "@/lib/media-url";
import { toApiError, useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect, type RegionEditorProps } from "@/lib/ui/RegionEditor";
import { useCurrentProject } from "@/features/projects/project-store";
import { completeRenderSpec } from "@/features/editor/model";
import { createPreset, listPresets } from "@/features/presets/api";
import { getProviderSettings } from "@/features/settings/api";
import {
  clearSourceVoiceReference, getEditorState, getSource, saveSetup, startSource, uploadSourceVoiceReference,
} from "./api";
import {
  DEFAULT_FONT_SIZE_PX, SAMPLE_LINE, SETUP_STATUS_LABEL, fontSizeForBox, SUBTITLE_BOX_ID, applyBoxes, applyPreset, boxesFromSpec, canStartFrom,
  draftFromServer, newId, presetFromDraft, sameDraft, setSubtitleCover, setupErrors, setupPayload, subtitleCover,
  type SetupBox, type SetupBoxKind, type SetupDraft,
} from "./video-setup-model";
import "./video-setup.css";

export type { SetupBox, SetupBoxKind, SetupDraft } from "./video-setup-model";

const KIND: Record<SetupBoxKind, { label: string; tone: EditableRect["tone"] }> = {
  subtitle: { label: "Subtitle box", tone: "region" },
  logo: { label: "Logo box", tone: "mask" },
  watermark: { label: "Watermark", tone: "watermark" },
};
const MODES: { value: ExtractionMode; label: string }[] = [
  { value: "ocr", label: "Read the burned-in subtitles (OCR)" },
  { value: "hybrid", label: "OCR + speech (hybrid)" },
  { value: "asr", label: "Speech only (no subtitle box needed)" },
];
const MUSIC: { value: MusicMode; label: string }[] = [
  { value: "original", label: "Keep original audio" },
  { value: "background_only", label: "Remove voices, keep music" },
  { value: "background_plus_vocals", label: "Keep music + quiet original voices" },
];
const CROPS: CropPreset[] = ["original", "9:16", "16:9", "1:1", "4:5"];
const NEW_SUBTITLE_ID = "subtitle-box-new";

/** "#RRGGBBAA" (engine Color) ↔ "#rrggbb" (input[type=color]); the alpha is kept. */
const rgbOf = (c: string | null | undefined, fallback = "#000000") => (c ? `#${c.slice(1, 7)}` : fallback).toLowerCase();
const withRgb = (rgb: string, old: string | null | undefined, alpha = "FF") => `#${rgb.slice(1).toUpperCase()}${old ? old.slice(7, 9) : alpha}`;

function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return <div className="field"><label className="form-label" htmlFor={id}>{label}</label>{children(id)}</div>;
}

/** Approximate the Vietnamese line inside the box (the engine's ASS placement is exact; this is the drawing aid). */
function SubtitleSample({ style, rect, frameHeight }: { style: SubtitleStyle; rect: EditableRect["rect"]; frameHeight: number }) {
  const boxPx = Math.max(rect.height * frameHeight, 1);
  return <div className="setup-sample" aria-hidden="true">
    <span style={{
      fontSize: `${(style.font_size_px / boxPx) * 100}cqh`,
      color: rgbOf(style.primary_color, "#ffffff"),
      background: style.background_rgba ? rgbOf(style.background_rgba) : "transparent",
      WebkitTextStroke: style.outline_px ? `${Math.min(style.outline_px, 4) / 2}px ${rgbOf(style.outline_color)}` : undefined,
    }}>{SAMPLE_LINE}</span>
  </div>;
}

export interface VideoSetupPageProps {
  title: string;
  frame: RegionEditorProps["frame"];
  draft: SetupDraft;
  onChange(draft: SetupDraft): void;
  onSave(): void;
  onStart(): void;
  busy?: boolean;
  dirty?: boolean;
  canStart?: boolean;
  statusLabel?: string;
  conflict?: ReactNode;
  error?: ReactNode;
  notice?: ReactNode;
  backLink?: ReactNode;
  advancedExtraction?: ReactNode;
  voicePanel?: ReactNode;
  presetPanel?: ReactNode;
}

/** Controlled setup UI; the route owns loading, revision conflicts, persistence and job start. */
export function VideoSetupPage({ title, frame, draft, onChange, onSave, onStart, busy = false, dirty = false, canStart = true,
  statusLabel, conflict, error, notice, backLink, advancedExtraction, voicePanel, presetPanel }: VideoSetupPageProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const [kind, setKind] = useState<SetupBoxKind>("subtitle");
  const id = useId();
  const spec = draft.render_spec;
  const boxes = boxesFromSpec(spec);
  const errors = setupErrors(draft);
  const setSpec = (patch: Partial<RenderSpecValue>) => onChange({ ...draft, render_spec: { ...spec, ...patch } });
  const setStyle = (patch: Partial<SubtitleStyle>) => setSpec({ subtitle_style: { ...spec.subtitle_style, ...patch } });
  const setAudio = (patch: Partial<RenderSpecValue["audio"]>) => setSpec({ audio: { ...spec.audio, ...patch } });
  const setTransform = (patch: Partial<RenderSpecValue["transform"]>) => setSpec({ transform: { ...spec.transform, ...patch } });

  const updateBoxes = (rects: EditableRect[]) => {
    if (busy) return;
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
    let nextSpec = applyBoxes(spec, next);
    const firstBox = !spec.subtitle_box && nextSpec.subtitle_box;
    if (firstBox && nextSpec.subtitle_style.font_size_px === DEFAULT_FONT_SIZE_PX) {
      // Plan B §4.1: an untouched size follows the first box drawn (two lines fit in the box).
      nextSpec = { ...nextSpec, subtitle_style: { ...nextSpec.subtitle_style, font_size_px: fontSizeForBox(firstBox.height * frame.height) } };
    }
    onChange({ ...draft, render_spec: nextSpec });
    const made = created[0];
    if (made) setSelected(kind === "subtitle" ? SUBTITLE_BOX_ID : made.id);
  };
  const remove = (boxId: string) => updateBoxes(boxes.filter((b) => b.id !== boxId));
  const cover = subtitleCover(spec);
  const mark = spec.watermarks?.find((w) => w.id === selected) ?? null;
  const editMark = (patch: Partial<NonNullable<typeof mark>>) => {
    if (mark) setSpec({ watermarks: (spec.watermarks ?? []).map((w) => (w.id === mark.id ? { ...w, ...patch } : w)) });
  };
  const style = spec.subtitle_style;

  return <div className="editor-page video-setup-page">
    {backLink}
    <div className="page-heading"><div><div className="eyebrow">VIDEO SETUP{statusLabel ? ` · ${statusLabel.toUpperCase()}` : ""}</div><h1>{title}</h1>
      <p>Pause on a frame with subtitles, then draw the boxes on this video.</p></div></div>
    {conflict}
    {error}
    {notice}
    <div className="setup-grid">
      <section className="editor-section setup-player" aria-label="Player and stage">
        <h2>Player &amp; stage</h2>
        <fieldset disabled={busy} className="setup-stage-fieldset">
          <RegionEditor label={KIND[kind].label} defaultTone={KIND[kind].tone} frame={frame} rects={boxes} selectedId={selected}
            onSelect={setSelected} maxRects={100} onChange={updateBoxes}
            createId={() => (kind === "subtitle" ? (boxes.some((b) => b.kind === "subtitle") ? NEW_SUBTITLE_ID : SUBTITLE_BOX_ID) : newId())}
            renderRect={(r) => (r.id === SUBTITLE_BOX_ID ? <SubtitleSample style={style} rect={r.rect} frameHeight={frame.height} /> : null)} />
        </fieldset>
        <p className="field-help">Drawing on empty space adds a {KIND[kind].label.toLowerCase()}. Arrow keys move the selected box; Shift + arrow resizes it.
          The sample line is an approximation — the preview render shows the exact result.</p>
      </section>
      <aside className="setup-sidebar">
        <section className="editor-section" aria-label="Boxes"><h2>Boxes</h2>
          <div className="heading-actions">{(Object.keys(KIND) as SetupBoxKind[]).map((k) => <button key={k} type="button"
            className={`button ${kind === k ? "primary" : "secondary"}`} aria-pressed={kind === k} disabled={busy}
            onClick={() => setKind(k)}>Draw {KIND[k].label.toLowerCase()}</button>)}</div>
          <ul className="setup-box-list">{boxes.map((box) => <li key={box.id}>
            <button type="button" className={`setup-box-row ${selected === box.id ? "is-selected" : ""}`} disabled={busy}
              aria-pressed={selected === box.id} onClick={() => setSelected(box.id)}>{box.label}</button>
            <button type="button" className="button secondary" disabled={busy} aria-label={`Remove ${box.label}`} onClick={() => remove(box.id)}>Remove</button>
          </li>)}</ul>
          {cover && <Field label="Original subtitles">{(fid) => <select id={fid} className="form-input" disabled={busy} value={cover.mode}
            onChange={(e) => onChange({ ...draft, render_spec: setSubtitleCover(spec, e.target.value as "blur" | "solid") })}>
            <option value="blur">Blur</option><option value="solid">Solid fill</option></select>}</Field>}
          <Field label="Read subtitles with">{(fid) => <select id={fid} className="form-input" disabled={busy} value={draft.extraction_mode}
            onChange={(e) => onChange({ ...draft, extraction_mode: e.target.value as ExtractionMode })}>
            {MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            {!MODES.some((m) => m.value === draft.extraction_mode) && <option value={draft.extraction_mode}>{draft.extraction_mode}</option>}
          </select>}</Field>
          {errors.map((e) => <p key={e} className="field-error">{e}</p>)}
        </section>
        <section className="editor-section" aria-label="Watermarks"><h2>Watermarks</h2>
          {!mark && <p className="field-help">Draw a watermark box, then select it to edit its text.</p>}
          {mark && mark.kind === "text" && <Field label="Watermark text">{(fid) => <input id={fid} className="form-input" disabled={busy} value={mark.text ?? ""}
            maxLength={200} onChange={(e) => editMark({ text: e.target.value })} />}</Field>}
          {mark && mark.kind === "image" && <p className="field-help">Image watermark (edit the image in the editor).</p>}
          {mark && <Field label={`Opacity ${Math.round(mark.opacity * 100)}%`}>{(fid) => <input id={fid} type="range" min={0} max={1} step={0.05}
            disabled={busy} value={mark.opacity} onChange={(e) => editMark({ opacity: Number(e.target.value) })} />}</Field>}
        </section>
        <section className="editor-section" aria-label="Look and sound"><h2>Look &amp; sound</h2>
          <Field label="Subtitle size (px)">{(fid) => <input id={fid} className="form-input" type="number" min={8} max={200} disabled={busy}
            value={style.font_size_px} onChange={(e) => setStyle({ font_size_px: Math.min(200, Math.max(8, Math.round(Number(e.target.value) || 8))) })} />}</Field>
          <div className="setup-row">
            <Field label="Text colour">{(fid) => <input id={fid} type="color" disabled={busy} value={rgbOf(style.primary_color, "#ffffff")}
              onChange={(e) => setStyle({ primary_color: withRgb(e.target.value, style.primary_color) })} />}</Field>
            <Field label="Outline colour">{(fid) => <input id={fid} type="color" disabled={busy} value={rgbOf(style.outline_color)}
              onChange={(e) => setStyle({ outline_color: withRgb(e.target.value, style.outline_color) })} />}</Field>
            <Field label="Outline (px)">{(fid) => <input id={fid} className="form-input" type="number" min={0} max={20} step={0.5} disabled={busy}
              value={style.outline_px} onChange={(e) => setStyle({ outline_px: Math.max(0, Number(e.target.value) || 0) })} />}</Field>
          </div>
          <label className="form-label inline"><input type="checkbox" disabled={busy} checked={!!style.background_rgba}
            onChange={(e) => setStyle({ background_rgba: e.target.checked ? "#000000B3" : null })} /> Background behind subtitles</label>
          {style.background_rgba && <Field label="Background colour">{(fid) => <input id={fid} type="color" disabled={busy} value={rgbOf(style.background_rgba)}
            onChange={(e) => setStyle({ background_rgba: withRgb(e.target.value, style.background_rgba, "B3") })} />}</Field>}
          <Field label={`Original volume ${Math.round(spec.audio.original_volume * 100)}%`}>{(fid) => <input id={fid} type="range" min={0} max={2} step={0.05}
            disabled={busy} value={spec.audio.original_volume} onChange={(e) => setAudio({ original_volume: Number(e.target.value) })} />}</Field>
          <Field label={`Vietnamese voice volume ${Math.round(spec.audio.voice_volume * 100)}%`}>{(fid) => <input id={fid} type="range" min={0} max={2} step={0.05}
            disabled={busy} value={spec.audio.voice_volume} onChange={(e) => setAudio({ voice_volume: Number(e.target.value) })} />}</Field>
          <Field label="Background music">{(fid) => <select id={fid} className="form-input" disabled={busy} value={spec.audio.music_mode}
            onChange={(e) => setAudio({ music_mode: e.target.value as MusicMode })}>{MUSIC.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select>}</Field>
          <label className="form-label inline"><input type="checkbox" disabled={busy} checked={spec.transform.mirror}
            onChange={(e) => setTransform({ mirror: e.target.checked })} /> Mirror the video</label>
          <Field label="Output shape">{(fid) => <select id={fid} className="form-input" disabled={busy} value={spec.transform.crop_preset}
            onChange={(e) => setTransform({ crop_preset: e.target.value as CropPreset, crop_rect: null })}>
            {CROPS.map((c) => <option key={c} value={c}>{c === "original" ? "Original" : c}</option>)}
            {!CROPS.includes(spec.transform.crop_preset) && <option value={spec.transform.crop_preset}>{spec.transform.crop_preset}</option>}
          </select>}</Field>
        </section>
        <section className="editor-section" aria-label="Voice"><h2>Voice</h2>{voicePanel}</section>
        <section className="editor-section" aria-label="Preset"><h2>Preset</h2>{presetPanel}</section>
        {advancedExtraction}
      </aside>
    </div>
    <footer className="setup-footer"><span className="field-help" id={`${id}-footer`}>{dirty ? "Save setup before starting" : canStart ? "Ready to start" : "Complete the setup to start"}</span>
      <div className="heading-actions">
        <button type="button" className="button secondary" disabled={busy || !!conflict || !dirty || errors.length > 0} onClick={onSave}>Save setup</button>
        <button type="button" className="button primary" disabled={busy || dirty || !!conflict || !canStart} onClick={onStart}>Start</button>
      </div></footer>
  </div>;
}

/** Voice: the provider voice, or for local cloning the source's own reference clip (never the preset library). */
function VoicePanel({ projectId, settings, onChange, providers, busy, locked, onUpload, onClear }: {
  projectId: string; settings: LocalizationSettings | null; onChange(s: LocalizationSettings): void; providers: ProviderSettingsView[] | null;
  busy: boolean; locked: boolean; onUpload(file: File, transcript: string): void; onClear(): void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [transcript, setTranscript] = useState("");
  const voice = settings?.voice;
  const referenceUrl = useMediaUrl(projectId, voice?.reference_artifact_id ?? null);
  if (!settings || !voice) return <p className="field-help">Save the setup once to get the default free voice settings.</p>;
  const tts = providers?.filter((p) => p.role === "tts") ?? [];
  const current = tts.find((p) => p.provider_id === voice.provider);
  const voices = current?.capabilities.voices ?? [];
  const setVoice = (patch: Partial<typeof voice>) => onChange({ ...settings, voice: { ...voice, ...patch } });
  return <>
    <Field label="Voice provider">{(fid) => <select id={fid} className="form-input" disabled={busy} value={voice.provider}
      onChange={(e) => setVoice({ provider: e.target.value })}>
      {!tts.some((p) => p.provider_id === voice.provider) && <option value={voice.provider}>{voice.provider}</option>}
      {tts.map((p) => <option key={p.provider_id} value={p.provider_id}>{p.provider_id}</option>)}</select>}</Field>
    {voices.length > 0 && <Field label="Voice">{(fid) => <select id={fid} className="form-input" disabled={busy} value={voice.voice_id}
      onChange={(e) => setVoice({ voice_id: e.target.value })}>
      {!voices.some((v) => v.voice_id === voice.voice_id) && <option value={voice.voice_id}>{voice.voice_id}</option>}
      {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{v.label}</option>)}</select>}</Field>}
    <h3 className="subheading">Reference voice (local cloning)</h3>
    {voice.reference_artifact_id ? <div className="setup-reference">
      <p className="field-help">“{voice.reference_text}”</p>
      {referenceUrl && <audio controls src={referenceUrl} aria-label="Play reference voice" />}
      <button type="button" className="button secondary" disabled={busy || locked} onClick={onClear}>Remove reference</button>
    </div> : <p className="field-help">No reference clip: the provider voice is used.</p>}
    <Field label="Reference clip (3–15 s)">{(fid) => <input id={fid} type="file" accept="audio/*" disabled={busy || locked}
      onChange={(e) => setFile(e.target.files?.[0] ?? null)} />}</Field>
    <Field label="What the clip says">{(fid) => <input id={fid} className="form-input" maxLength={500} disabled={busy || locked} value={transcript}
      onChange={(e) => setTranscript(e.target.value)} />}</Field>
    {locked && <p className="field-help">Save the setup before changing the reference clip.</p>}
    <button type="button" className="button secondary" disabled={busy || locked || !file || !transcript.trim()}
      onClick={() => { if (file) onUpload(file, transcript); }}>Use this clip</button>
  </>;
}

function PresetPanel({ presets, busy, onApply, onSaveAs }: {
  presets: Preset[] | null; busy: boolean; onApply(p: Preset): void; onSaveAs(name: string): void;
}) {
  const [presetId, setPresetId] = useState("");
  const [name, setName] = useState("");
  const chosen = presets?.find((p) => p.id === presetId) ?? null;
  return <>
    <Field label="Preset">{(fid) => <select id={fid} className="form-input" disabled={busy || !presets?.length} value={presetId}
      onChange={(e) => setPresetId(e.target.value)}>
      <option value="">Choose a preset…</option>{(presets ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}</Field>
    <button type="button" className="button secondary" disabled={busy || !chosen} onClick={() => { if (chosen) onApply(chosen); }}>Apply preset</button>
    <p className="field-help">Fills everything except the boxes, or the boxes too when the preset has them.</p>
    <Field label="New preset name">{(fid) => <input id={fid} className="form-input" maxLength={120} disabled={busy} value={name}
      onChange={(e) => setName(e.target.value)} />}</Field>
    <button type="button" className="button secondary" disabled={busy || !name.trim()} onClick={() => { onSaveAs(name.trim()); setName(""); }}>Save as preset</button>
  </>;
}

/** Route `sources/:sourceId/setup`: loads the source, saves with one CAS request and starts the rest of the pipeline. */
export function VideoSetupRoute() {
  const { sourceId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const data = useResource(async () => {
    const [detail, editor] = await Promise.all([getSource(api, project.id, sourceId), getEditorState(api, project.id, sourceId)]);
    return { detail, editor };
  }, [api, project.id, sourceId, generation]);
  const providers = useResource<ProviderSettingsView[] | null>(() => getProviderSettings(api).then((r) => r.providers).catch(() => null), [api, generation]);
  const presets = useResource<Preset[] | null>(() => listPresets(api).catch(() => null), [api, generation]);
  const [draft, setDraft] = useState<SetupDraft | null>(null);
  const [baseline, setBaseline] = useState<SetupDraft | null>(null);
  const [adoptedFrom, setAdoptedFrom] = useState<{ detail: SourceDetail; editor: EditorState } | null>(null);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  const loaded = data.data ?? null;
  if (loaded && loaded !== adoptedFrom) {
    const saved = draftFromServer(loaded.editor, loaded.detail);
    setAdoptedFrom(loaded);
    setBaseline(saved);
    // An unsaved draft survives a reload (e.g. after a conflict); a clean one follows the server.
    if (!draft || !baseline || sameDraft(draft, baseline)) setDraft(saved);
  }
  if (data.error && !loaded) return <ErrorBanner error={data.error} onRetry={() => void data.reload()} />;
  if (!loaded || !draft) return <div className="page-heading"><div><h1>Video setup</h1><p>Loading…</p></div></div>;
  const { detail, editor } = loaded;
  const source = detail.source;
  const dirty = !sameDraft(draft, baseline);

  const run = async (work: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setNotice(null);
    try { await work(); } catch (e) {
      const err = toApiError(e);
      if (err.code === "REVISION_CONFLICT") setConflict(true); else setError(err);
    } finally { inFlight.current = false; setBusy(false); }
  };
  const save = () => run(async () => {
    const saved = await saveSetup(api, project.id, sourceId, setupPayload(draft, editor, detail));
    const next = { ...draft, render_spec: completeRenderSpec(saved.render_spec), localization_settings: saved.localization_settings ?? null };
    setDraft(next); setBaseline(next);
    await data.reload();
    setNotice("Setup saved.");
  });
  const start = () => run(async () => {
    const r = await startSource(api, project.id, sourceId, {
      expected_editor_revision: editor.editor_revision,
      expected_extraction_config_revision: detail.extraction_config?.revision ?? null,
      until: "preview_rendered",
    });
    await data.reload();
    setNotice(r.started ? "Started: extract → translate → voice → preview." : "This video is already processing.");
  });
  const reloadDiscarding = async () => {
    setConflict(false); setDraft(null); setBaseline(null); setAdoptedFrom(null);
    await data.reload();
  };
  const upload = (file: File, transcript: string) => run(async () => {
    await uploadSourceVoiceReference(api, project.id, sourceId, editor.editor_revision, file, transcript);
    await data.reload();
    setNotice("Reference voice saved for this video.");
  });
  const clear = () => run(async () => {
    await clearSourceVoiceReference(api, project.id, sourceId, editor.editor_revision);
    await data.reload();
  });
  const saveAsPreset = (name: string) => run(async () => {
    const created = await createPreset(api, presetFromDraft(name, draft, detail));
    await presets.reload();
    setNotice(`Preset “${created.name}” saved.`);
  });

  return <FramePicker projectId={project.id} thumbnailArtifactId={detail.thumbnail_artifact_id} videoArtifactId={detail.proxy_artifact_id ?? detail.source_artifact_id}
    width={source.width ?? null} height={source.height ?? null}>
    {(frame) => <VideoSetupPage
      title={source.title ?? source.source_ref}
      frame={frame}
      draft={draft}
      onChange={setDraft}
      onSave={() => void save()}
      onStart={() => void start()}
      busy={busy || source.source_status !== "downloaded"}
      dirty={dirty}
      canStart={canStartFrom(detail.setup_status) && setupErrors(draft).length === 0}
      statusLabel={SETUP_STATUS_LABEL[detail.setup_status]}
      conflict={conflict ? <div className="warn-banner" role="alert"><span>This video was changed elsewhere. Reload to continue (your unsaved changes are discarded).</span>
        <button type="button" className="button secondary" onClick={() => void reloadDiscarding()}>Reload</button></div> : null}
      error={<ErrorBanner error={error} onDismiss={() => setError(null)} />}
      notice={notice ? <div className="setup-notice" role="status"><span>{notice}</span>
        <Link className="text-link" to={paths.editor(project.id, sourceId)}>Open editor</Link></div> : null}
      backLink={<Link className="text-link back-button" to={source.batch_id ? paths.batch(project.id, source.batch_id) : paths.project(project.id)}>← Back</Link>}
      advancedExtraction={<p className="field-help"><Link to={paths.extraction(project.id, sourceId)}>Advanced extraction settings</Link></p>}
      voicePanel={<VoicePanel projectId={project.id} settings={draft.localization_settings} providers={providers.data ?? null} busy={busy}
        locked={dirty} onChange={(s) => setDraft({ ...draft, localization_settings: s })} onUpload={upload} onClear={clear} />}
      presetPanel={<PresetPanel presets={presets.data ?? null} busy={busy}
        onApply={(p) => setDraft(applyPreset(draft, p))} onSaveAs={(n) => void saveAsPreset(n)} />}
    />}
  </FramePicker>;
}
