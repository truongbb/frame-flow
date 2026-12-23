import { useEffect, useId, useRef, useState, type ReactNode, type CSSProperties } from "react";
import { Link, useParams } from "react-router";
import { paths } from "@/app/paths";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type {
  CropPreset, EditorState, LocalizationSettings, MusicMode, Preset, ProviderSettingsView, RenderSpecValue,
  SourceDetail, SubtitleStyle, WorkflowMode,
} from "@/lib/api/types";
import { useMediaUrl } from "@/lib/media-url";
import { toApiError, useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor, type EditableRect, type RegionEditorProps } from "@/lib/ui/RegionEditor";
import { useCurrentProject } from "@/features/projects/project-store";
import { completeRenderSpec } from "@/features/editor/model";
import { createPreset, fetchPresetAssetBlob, listPresetAssets, listPresets } from "@/features/presets/api";
import { getProviderSettings, getVoiceEngines, getWorkflowSettings } from "@/features/settings/api";
import {
  clearSourceVoiceReference, getEditorState, getSource, putSourceVoiceEngine, putSourceWorkflow, saveSetup, startSource, uploadSourceVoiceReference,
  type VoiceEngine,
} from "./api";
import { VoiceEngineField } from "./VoiceEngineField";
import {
  DEFAULT_FONT_SIZE_PX, SAMPLE_LINE, SETUP_STATUS_LABEL, fontSizeForBox, SUBTITLE_BOX_ID, applyBoxes, applyPreset, boxesFromSpec, canStartFrom,
  draftFromServer, newId, presetFromDraft, sameDraft, setSubtitleCover, setupErrors, setupPayload, subtitleCover,
  type SetupBox, type SetupBoxKind, type SetupDraft,
  CLONE_PROVIDERS,
} from "./video-setup-model";
import { notify } from "@/lib/ui/notifications";
import { JobActions } from "@/features/jobs/JobActions";
import { useJob, useSyncOptional } from "@/features/jobs/sync-context";
import { JobProgress } from "@/lib/ui/JobProgress";
import { jobKindLabel } from "@/features/jobs/states";
import { Icon } from "@/lib/ui/Icon";
import { WorkspaceActions } from "./SourceLayout";
import { TRANSCRIPT_MAX, transcriptFromFile } from "./transcript-file";
import { PipelineStartDialog, type PipelineUntil } from "./PipelineStartDialog";
import { WorkflowModePicker } from "./WorkflowModePicker";
import { AIChosenSettings } from "./AIChosenSettings";

export type { SetupBox, SetupBoxKind, SetupDraft } from "./video-setup-model";

const KIND: Record<SetupBoxKind, { label: string; tone: EditableRect["tone"] }> = {
  subtitle: { label: "Subtitle box", tone: "region" },
  logo: { label: "Logo box", tone: "mask" },
  watermark: { label: "Watermark", tone: "watermark" },
};
const MUSIC: { value: MusicMode; label: string }[] = [
  { value: "original", label: "Keep original audio" },
  { value: "background_only", label: "Remove voices, keep music" },
  { value: "background_plus_vocals", label: "Keep music + quiet original voices" },
];
const CROPS: CropPreset[] = ["original", "9:16", "16:9", "1:1", "4:5"];
const NEW_SUBTITLE_ID = "subtitle-box-new";
// Moved to video-setup-model.ts so the studio does not import this page (deleted in P2 Task 15).
export { CLONE_PROVIDERS };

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

/** One collapsible step of the setup form; `aiNote` marks a step the AI checks/fixes in AI review. */
function SetupGroup({ title, aiNote = false, children }: { title: string; aiNote?: boolean; children: ReactNode }) {
  return <details className="setup-group" open>
    <summary>{title}</summary>
    <div className="setup-group-body">
      {aiNote && <p className="field-help setup-ai-note">AI sẽ kiểm tra/sửa</p>}
      {children}
    </div>
  </details>;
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
  voicePanel?: ReactNode;
  /** Preset picker shown in the workspace header next to Save/Start. */
  presetMenu?: ReactNode;
  /** Frame-time control; rendered directly under the video stage. */
  frameControls?: ReactNode;
  /** Retry of a failed step, shown in the workspace header. */
  retryAction?: ReactNode;
  /** Progress and blocking reasons shown at the top of the inspector. */
  statusNotes?: ReactNode;
  startLabel?: string;
  /** Effective workflow mode; manual (the default) keeps the full form, ai_review marks AI-checked steps, ai_auto shows only `modePicker` and `aiChosen`. */
  mode?: WorkflowMode;
  /** Mode radios + note (+ Bắt đầu in AI modes), shown at the top of the inspector. */
  modePicker?: ReactNode;
  /** Read-only AI-chosen settings (ai_auto). */
  aiChosen?: ReactNode;
  /** Voice engine picker for ai_auto, where the Voice group is hidden. */
  aiEngine?: ReactNode;
}

/** Controlled setup UI; the route owns loading, revision conflicts, persistence and job start. */
export function VideoSetupPage({ title, frame, draft, onChange, onSave, onStart, busy = false, dirty = false, canStart = true,
  statusLabel, conflict, error, notice, backLink, voicePanel, presetMenu, frameControls, retryAction, statusNotes, startLabel = "Start", mode = "manual", modePicker, aiChosen, aiEngine }: VideoSetupPageProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const [kind, setKind] = useState<SetupBoxKind>("subtitle");
  const t = useT();
  const spec = draft.render_spec;
  const boxes = boxesFromSpec(spec);
  const errors = setupErrors(draft).map((key) => t(key));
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
  const aiAuto = mode === "ai_auto";
  const aiReview = mode === "ai_review";
  const header = <header className="setup-title"><h1 title={title}>{title}</h1>{statusLabel && <span className="status-pill">{statusLabel}</span>}</header>;
  const status = <div className="setup-status" role="status">
    <p className={`setup-readiness ${dirty ? "is-dirty" : canStart ? "is-ready" : ""}`}>{dirty ? "Unsaved changes — save setup before starting" : canStart ? "Ready to start" : statusLabel === SETUP_STATUS_LABEL.processing ? "Processing — follow the current step below." : "Complete the setup to start"}</p>
    {statusNotes}
  </div>;

  if (aiAuto) return <div className="editor-page video-setup-page">
    {backLink}
    {conflict}
    {error}
    {notice}
    <div className="setup-ai-auto">
      {header}
      {status}
      {modePicker}
      {aiEngine && <section className="editor-section" aria-label="Voice engine">{aiEngine}</section>}
      {aiChosen}
    </div>
    {retryAction && <WorkspaceActions>{retryAction}</WorkspaceActions>}
  </div>;

  return <div className="editor-page video-setup-page">
    {backLink}
    {conflict}
    {error}
    {notice}
    <div className="setup-grid">
      <div className="setup-left">
      <section className="editor-section setup-player" aria-label="Player and stage">
        <h2>Player &amp; stage</h2>
        <fieldset disabled={busy} className="setup-stage-fieldset" style={{ "--frame-ratio": frame.width / frame.height } as CSSProperties}>
          <RegionEditor label={KIND[kind].label} defaultTone={KIND[kind].tone} frame={frame} rects={boxes} selectedId={selected}
            onSelect={setSelected} maxRects={100} onChange={updateBoxes}
            createId={() => (kind === "subtitle" ? (boxes.some((b) => b.kind === "subtitle") ? NEW_SUBTITLE_ID : SUBTITLE_BOX_ID) : newId())}
            renderRect={(r) => (r.id === SUBTITLE_BOX_ID ? <SubtitleSample style={style} rect={r.rect} frameHeight={frame.height} /> : null)} />
        </fieldset>
        {frameControls}
        <p className="field-help">Drawing on empty space adds a {KIND[kind].label.toLowerCase()}. Arrow keys move the selected box; Shift + arrow resizes it.
          The sample line is an approximation — the preview render shows the exact result.</p>
      </section>
      </div>
      <aside className="setup-inspector">
        {header}
        {status}
        {modePicker}
        <div className="setup-sidebar">
          <SetupGroup title="Trích sub">
        <section className="editor-section" aria-label="Boxes">
          <div className="heading-actions">{(["subtitle", "logo"] as SetupBoxKind[]).map((k) => <button key={k} type="button"
            className={`button ${kind === k ? "primary" : "secondary"}`} aria-pressed={kind === k} disabled={busy}
            onClick={() => setKind(k)}>Draw {KIND[k].label.toLowerCase()}</button>)}</div>
          <ul className="setup-box-list" aria-label="Subtitle and logo boxes">{boxes.filter((box) => box.kind !== "watermark").map((box) => <li key={box.id}>
            <button type="button" className={`setup-box-row ${selected === box.id ? "is-selected" : ""}`} disabled={busy}
              aria-pressed={selected === box.id} onClick={() => setSelected(box.id)}>{box.label}</button>
            <button type="button" className="button danger icon-only" disabled={busy} aria-label={`Remove ${box.label}`} onClick={() => { remove(box.id); if (selected === box.id) setSelected(null); }}><Icon name="close" size={16} /></button>
          </li>)}</ul>
          {cover && <Field label="Original subtitles">{(fid) => <select id={fid} className="form-input" disabled={busy} value={cover.mode}
            onChange={(e) => onChange({ ...draft, render_spec: setSubtitleCover(spec, e.target.value as "blur" | "solid") })}>
            <option value="blur">Blur</option><option value="solid">Solid fill</option></select>}</Field>}
          {errors.map((e) => <p key={e} className="field-error">{e}</p>)}
        </section>
          </SetupGroup>
          <SetupGroup title="Dịch" aiNote={aiReview}>
            <p className="field-help">Bản dịch được tạo từ phụ đề đã trích; chỉnh từng câu trong Editor.</p>
          </SetupGroup>
          <SetupGroup title="Giọng" aiNote={aiReview}>
            <section className="editor-section" aria-label="Voice">{voicePanel}</section>
          </SetupGroup>
          <SetupGroup title="Hình ảnh & âm thanh">
        <section className="editor-section" aria-label="Look and sound">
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
        <section className="editor-section" aria-label="Watermarks">
          <button type="button" className={`button ${kind === "watermark" ? "primary" : "secondary"}`} aria-pressed={kind === "watermark"} disabled={busy} onClick={() => setKind("watermark")}><Icon name="plus" size={16} />Draw watermark</button>
          <ul className="setup-box-list watermark-list" aria-label="Watermark boxes">{boxes.filter((box) => box.kind === "watermark").map((box, i) => <li key={box.id}>
            <button type="button" className={`setup-box-row ${selected === box.id ? "is-selected" : ""}`} disabled={busy} aria-pressed={selected === box.id} onClick={() => setSelected(box.id)}>{box.label}</button>
            <button type="button" className="button danger icon-only" disabled={busy} aria-label={`Remove watermark ${i + 1}`} onClick={() => { remove(box.id); if (selected === box.id) setSelected(null); }}><Icon name="close" size={16} /></button>
          </li>)}</ul>
          {!mark && <p className="field-help">Draw a watermark box, then select it to edit its text.</p>}
          {mark && mark.kind === "text" && <Field label="Watermark text">{(fid) => <input id={fid} className="form-input" disabled={busy} value={mark.text ?? ""}
            maxLength={200} onChange={(e) => editMark({ text: e.target.value })} />}</Field>}
          {mark && mark.kind === "image" && <p className="field-help">Image watermark (edit the image in the editor).</p>}
          {mark && <Field label={`Opacity ${Math.round(mark.opacity * 100)}%`}>{(fid) => <input id={fid} type="range" min={0} max={1} step={0.05}
            disabled={busy} value={mark.opacity} onChange={(e) => editMark({ opacity: Number(e.target.value) })} />}</Field>}
        </section>
          </SetupGroup>
        </div>
      </aside>
      <WorkspaceActions>
        {presetMenu}
        {retryAction}
        <button type="button" className="button secondary" aria-label="Save setup" aria-busy={busy} disabled={busy || !!conflict || !dirty || errors.length > 0} onClick={onSave}><Icon name="save" size={16} />{busy ? "Working…" : "Save setup"}</button>
        {!aiReview && <button type="button" className="button primary" disabled={busy || dirty || !!conflict || !canStart} onClick={onStart}><Icon name="play" size={15} />{startLabel}</button>}
      </WorkspaceActions>
    </div>
  </div>;
}

/** Reference files stay in the route draft until Save setup uploads them. */
interface PendingReference { file: File | null; transcript: string }
function ReferenceAudio({ file }: { file: File }) {
  const ref = useRef<HTMLAudioElement>(null);
  useEffect(() => {
    const audio = ref.current;
    const url = URL.createObjectURL(file);
    if (audio) audio.src = url;
    return () => { if (audio) audio.removeAttribute("src"); URL.revokeObjectURL(url); };
  }, [file]);
  return <audio ref={ref} controls aria-label="Nghe giọng mẫu mới" />;
}
function VoicePanel({ projectId, settings, onChange, providers, engineField, busy, locked, pending, onPending, onClear, onSaveReference, libraryPresets, onSelectLibrary, selectedLibraryId }: {
  projectId: string; settings: LocalizationSettings | null; onChange(s: LocalizationSettings): void; providers: ProviderSettingsView[] | null;
  /** Per-video engine picker; replaces the provider select for clone voices. */
  engineField: ReactNode;
  busy: boolean; locked: boolean; pending: PendingReference; onPending(p: PendingReference): void; onClear(): void;
  onSaveReference?: () => void;
  libraryPresets?: Preset[] | null;
  selectedLibraryId?: string | null;
  onSelectLibrary?: (presetId: string) => void;
}) {
  const voice = settings?.voice;
  const referenceUrl = useMediaUrl(projectId, voice?.reference_artifact_id ?? null);
  const tts = providers?.filter((p) => p.role === "tts") ?? [];
  const current = tts.find((p) => p.provider_id === voice?.provider);
  const voices = current?.capabilities.voices ?? [];
  const localVoice = !voice || CLONE_PROVIDERS.includes(voice.provider);
  const setVoice = (patch: Partial<NonNullable<typeof voice>>) => {
    if (settings && voice) onChange({ ...settings, voice: { ...voice, ...patch } });
  };
  return <>
    {engineField}
    {voice && !engineField && <Field label="Voice provider">{(fid) => <select id={fid} className="form-input" disabled={busy} value={voice.provider}
      onChange={(e) => setVoice({ provider: e.target.value })}>
      {!tts.some((p) => p.provider_id === voice.provider) && <option value={voice.provider}>{voice.provider}</option>}
      {tts.map((p) => <option key={p.provider_id} value={p.provider_id}>{p.provider_id}</option>)}</select>}</Field>}
    {voice && voices.length > 0 && <Field label="Voice">{(fid) => <select id={fid} className="form-input" disabled={busy} value={voice.voice_id}
      onChange={(e) => setVoice({ voice_id: e.target.value })}>
      {!voices.some((v) => v.voice_id === voice.voice_id) && <option value={voice.voice_id}>{voice.voice_id}</option>}
      {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{v.label}</option>)}</select>}</Field>}
    <h3 className="subheading">Reference voice</h3>
    {localVoice && <p className="field-help">Giọng mẫu được lưu cho video và dùng chung khi đổi F5, ViZipVoice hoặc VieNeu-TTS. Bạn có thể nghe và thay mẫu ở đây.</p>}
    {onSelectLibrary && <Field label="Chọn giọng từ thư viện">{(fid) => <select id={fid} className="form-input" value={selectedLibraryId ?? ""} disabled={busy || !libraryPresets}
      onChange={(e) => { if (e.target.value) onSelectLibrary(e.target.value); }}>
      <option value="">Chọn audio mẫu đã lưu…</option>
      {libraryPresets?.filter((p) => p.voice?.reference_asset_id).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>}</Field>}
    {voice?.reference_artifact_id ? <div className="setup-reference">
      {referenceUrl && <audio controls src={referenceUrl} aria-label="Play reference voice" />}
      <p className="reference-transcript">“{voice.reference_text}”</p>
      <button type="button" className="button danger small" disabled={busy || locked} onClick={onClear}>Remove reference</button>
    </div> : <p className={localVoice ? "callout tone-warn" : "field-help"}>{localVoice
      ? "Local voice cloning copies the voice of a short clip. Add a 3–15 s clip and type exactly what is said in it — the model uses the words to match the timing."
      : "No reference clip saved. The provider voice will be used."}</p>}
    <Field label={voice?.reference_artifact_id ? "Replace with a new clip (3–15 s)" : "Reference clip (3–15 s)"}>{(fid) => <input key={voice?.reference_artifact_id ?? "new"} id={fid} className="file-input" type="file" accept="audio/*" disabled={busy}
      onChange={(e) => onPending({ ...pending, file: e.target.files?.[0] ?? null })} />}</Field>
    {pending.file && <ReferenceAudio file={pending.file} />}
    {(pending.file || !voice?.reference_artifact_id) && <TranscriptField value={pending.transcript} busy={busy} onChange={(transcript) => onPending({ ...pending, transcript })} />}
    {pending.file && pending.transcript.trim() && <p className="field-help">The server will normalize the clip and validate its actual duration. The transcript must match the words spoken in the audio.</p>}
    {pending.file && <p className={pending.transcript.trim() ? "field-help" : "field-error"}>{pending.transcript.trim()
      ? `${pending.file.name} — ${onSaveReference ? "bấm Lưu giọng mẫu để áp dụng." : "will be saved with Save setup."}`
      : `${pending.file.name} — điền đúng lời nói trong audio để lưu giọng mẫu.`}</p>}
    {onSaveReference && pending.file && pending.transcript.trim() && <button type="button" className="button secondary small" disabled={busy || locked} onClick={onSaveReference}>Lưu giọng mẫu</button>}
  </>;
}

/** What the reference clip says: typed, pasted, or loaded from a .txt / .srt / .vtt file. */
function TranscriptField({ value, busy, onChange }: { value: string; busy: boolean; onChange(text: string): void }) {
  const id = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  return <div className="field transcript-field">
    <div className="field-label-row"><label className="form-label" htmlFor={id}>What the clip says</label>
      <button type="button" className="button secondary small" disabled={busy} onClick={() => fileInput.current?.click()}><Icon name="file-text" size={14} />Load from file</button>
      <input ref={fileInput} type="file" aria-label="Reference transcript file" accept=".txt,.srt,.vtt,text/plain" disabled={busy} hidden onChange={(e) => {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file) return;
        setFileError(null);
        void transcriptFromFile(file).then((text) => {
          if (text) onChange(text); else setFileError(`${file.name} has no readable text.`);
        }).catch(() => setFileError(`${file.name} could not be read.`));
      }} />
    </div>
    <textarea id={id} aria-describedby={`${id}-count`} className="form-input transcript-input" rows={5} maxLength={TRANSCRIPT_MAX} disabled={busy} value={value}
      placeholder="Type or paste the exact words spoken in the clip, in its language." onChange={(e) => onChange(e.target.value)} />
    <div className="field-foot"><span className="field-help">Text from a subtitle file is used without its timings.</span><span id={`${id}-count`} className="char-count">{value.length} / {TRANSCRIPT_MAX} characters maximum</span></div>
    {fileError && <p className="field-error">{fileError}</p>}
  </div>;
}

/** Apply a saved preset or save this video's setup as a new one; opens from the workspace header. */
function PresetMenu({ presets, busy, onApply, onSaveAs }: {
  presets: Preset[] | null; busy: boolean; onApply(p: Preset): void; onSaveAs(name: string): void;
}) {
  const [open, setOpen] = useState(false);
  const [presetId, setPresetId] = useState("");
  const [name, setName] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => { if (root.current && !root.current.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", key); };
  }, [open]);
  const chosen = presets?.find((p) => p.id === presetId) ?? null;
  return <div className="menu-anchor" ref={root}>
    <button type="button" className="button secondary" aria-expanded={open} aria-controls={panelId} disabled={busy} onClick={() => setOpen((v) => !v)}>
      <Icon name="layers" size={16} />Preset<Icon name="chevron-down" size={14} /></button>
    {open && <div className="menu-panel" id={panelId} role="dialog" aria-label="Presets">
      <Field label="Apply a preset">{(fid) => <select id={fid} className="form-input" disabled={busy || !presets?.length} value={presetId}
        onChange={(e) => setPresetId(e.target.value)}>
        <option value="">{presets?.length ? "Choose a preset…" : "No presets yet"}</option>{(presets ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}</Field>
      <p className="field-help">Fills everything except the boxes, or the boxes too when the preset has them.</p>
      <button type="button" className="button primary" disabled={busy || !chosen} onClick={() => { if (chosen) { onApply(chosen); setOpen(false); } }}>Apply preset</button>
      <hr />
      <Field label="Save this setup as a preset">{(fid) => <input id={fid} className="form-input" maxLength={120} disabled={busy} value={name}
        placeholder="Preset name" onChange={(e) => setName(e.target.value)} />}</Field>
      <button type="button" className="button secondary" disabled={busy || !name.trim()} onClick={() => { onSaveAs(name.trim()); setName(""); setOpen(false); }}>Save as preset</button>
    </div>}
  </div>;
}

/** Route `sources/:sourceId/setup`: loads the source, saves with one CAS request and starts the rest of the pipeline. */
export function VideoSetupRoute() {
  const { sourceId = "" } = useParams();
  // React Router reuses the element when only :sourceId changes; the key gives each video its
  // own state, so an unsaved AI note or draft never carries over to another video.
  return <VideoSetupForSource key={sourceId} sourceId={sourceId} />;
}

function VideoSetupForSource({ sourceId }: { sourceId: string }) {
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const engine = useSyncOptional();
  const data = useResource(async () => {
    const [detail, editor] = await Promise.all([getSource(api, project.id, sourceId), getEditorState(api, project.id, sourceId)]);
    return { detail, editor };
  }, [api, project.id, sourceId, generation]);
  const providers = useResource<ProviderSettingsView[] | null>(() => getProviderSettings(api).then((r) => r.providers).catch(() => null), [api, generation]);
  const presets = useResource<Preset[] | null>(() => listPresets(api).catch(() => null), [api, generation]);
  const workflowDefaults = useResource(() => getWorkflowSettings(api).catch(() => null), [api, generation]);
  const voiceEngines = useResource(() => getVoiceEngines(api).then((r) => r.engines).catch(() => null), [api, generation]);
  // undefined = untouched; null = follow Settings. Sent by Save setup only when it differs from the saved choice.
  const [engineEdit, setEngineEdit] = useState<VoiceEngine | null | undefined>(undefined);
  const [noteEdit, setNoteEdit] = useState<string | null>(null);
  const [draft, setDraft] = useState<SetupDraft | null>(null);
  const [baseline, setBaseline] = useState<SetupDraft | null>(null);
  const [adoptedFrom, setAdoptedFrom] = useState<{ detail: SourceDetail; editor: EditorState } | null>(null);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [startDialog, setStartDialog] = useState(false);
  const inFlight = useRef(false);
  const [pendingReference, setPendingReference] = useState<PendingReference>({ file: null, transcript: "" });
  const [selectedLibraryId, setSelectedLibraryId] = useState<string | null>(null);
  const savedVoice = data.data?.editor.localization_settings?.voice;
  const libraryMatch = useResource(async () => {
    if (!savedVoice?.reference_sha256 || !savedVoice.reference_artifact_id) return null;
    const matches = await Promise.all((presets.data ?? []).filter((p) => p.voice?.reference_asset_id).map(async (preset) => {
      const assets = await listPresetAssets(api, preset.id).catch(() => []);
      return assets.some((a) => a.id === preset.voice?.reference_asset_id && a.kind === "voice_reference"
        && a.sha256 === savedVoice.reference_sha256 && a.transcript === savedVoice.reference_text) ? preset.id : null;
    }));
    return matches.find((id) => id !== null) ?? null;
  }, [api, presets.data, savedVoice?.reference_sha256, savedVoice?.reference_artifact_id, savedVoice?.reference_text]);

  const loaded = data.data ?? null;
  const currentJob = loaded?.detail.current_job;
  const liveJob = useJob(currentJob?.id, currentJob);
  const reloadData = data.reload;
  useEffect(() => {
    if (!engine) return;
    return engine.onJobEvent((event) => {
      if (event.source_video_id === sourceId && ["completed", "failed", "waiting_review", "cancelled"].includes(event.state)) void reloadData();
    });
  }, [engine, sourceId, reloadData]);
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
  const draftDirty = !sameDraft(draft, baseline);
  const engineChoice = engineEdit === undefined ? detail.voice_engine : engineEdit;
  const engineChanged = engineEdit !== undefined && engineEdit !== detail.voice_engine;
  const dirty = draftDirty || pendingReference.file !== null || engineChanged;
  const draftVoice = draft.localization_settings?.voice;
  const cloneVoice = !draftVoice || CLONE_PROVIDERS.includes(draftVoice.provider);
  // Without an override the video follows Settings; while a saved override exists Settings' own engine is only known from /settings/workflow.
  const settingsEngine = workflowDefaults.data?.voice_engine ?? (detail.voice_engine === null ? detail.effective_voice_engine : null);
  const retryable = !!detail.review.job_id && !!detail.review.job_state && ["failed", "cancelled", "waiting_review"].includes(detail.review.job_state);
  const mode = detail.effective_workflow_mode;
  const noteText = noteEdit ?? detail.workflow_note ?? "";
  const noteChanged = noteText !== (detail.workflow_note ?? "");
  const aiAuto = mode === "ai_auto";
  // ai_auto starts without any setup; the engine picks what to do from the effective mode.
  // Clone engines need a reference before any workflow mode can synthesize voice. AI auto
  // used to hide this requirement and only failed after spending model turns on translation.
  const referenceMissing = cloneVoice && !draftVoice?.reference_artifact_id;

  const run = async (work: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setNotice(null);
    try { await work(); } catch (e) {
      const err = toApiError(e);
      if (err.code === "REVISION_CONFLICT") setConflict(true); else setError(err);
    } finally { inFlight.current = false; setBusy(false); }
  };
  const save = () => run(async () => {
    // A clip without its transcript waits; everything else is saved now.
    const uploadClip = pendingReference.file !== null && pendingReference.transcript.trim() !== "";
    const saved = await saveSetup(api, project.id, sourceId, setupPayload(draft, editor, detail));
    let next = { ...draft, render_spec: completeRenderSpec(saved.render_spec), localization_settings: saved.localization_settings ?? null };
    // Adopt the first committed write even if the following audio upload fails.
    setDraft(next); setBaseline(next);
    try {
      if (engineChanged) {
        await putSourceVoiceEngine(api, project.id, sourceId, engineChoice);
        setEngineEdit(undefined);
      }
      if (uploadClip && pendingReference.file) {
        const reference = await uploadSourceVoiceReference(api, project.id, sourceId, saved.editor_revision, pendingReference.file, pendingReference.transcript);
        next = { ...next, localization_settings: reference.localization_settings };
        setDraft(next); setBaseline(next);
        setPendingReference({ file: null, transcript: "" });
      }
    } finally { await data.reload(); }
    if (pendingReference.file && !uploadClip) {
      setNotice("Setup saved. The reference clip is kept until you add what it says.");
      notify("Setup saved. Add the clip's transcript to save the reference voice.", "warning");
    } else { setNotice("Setup saved."); notify("Setup saved."); }
  });
  const start = (until: PipelineUntil) => run(async () => {
    if (noteChanged) await putSourceWorkflow(api, project.id, sourceId, { mode: detail.workflow_mode, note: noteText || null });
    const r = await startSource(api, project.id, sourceId, {
      expected_editor_revision: editor.editor_revision,
      expected_extraction_config_revision: detail.extraction_config?.revision ?? null,
      until,
    });
    await data.reload();
    setNoteEdit(null);
    setNotice(r.started ? mode !== "manual" ? "Đã bắt đầu: AI sẽ làm và dừng ở preview chờ bạn duyệt." : until === "translated" ? "Started: extract → translate → review Vietsub. Voice waits for you to continue." : "Started: extract → translate → voice → preview." : "This video is already processing.");
  }).finally(() => setStartDialog(false)); // A failed start also closes the dialog, so the page's error or conflict banner is visible.
  const changeMode = (next: WorkflowMode | null) => run(async () => {
    await putSourceWorkflow(api, project.id, sourceId, { mode: next, note: noteText || null });
    setNoteEdit(null);
    await data.reload();
  });
  // A running AI run owns the video: starting again would only report "already processing".
  const aiRunning = detail.workflow_status === "ai_running";
  const startable = !aiRunning && !referenceMissing && !pendingReference.file
    && (aiAuto ? canStartFrom(detail.setup_status, true) : canStartFrom(detail.setup_status))
    && (aiAuto || setupErrors(draft).length === 0);
  const reloadDiscarding = async () => {
    setConflict(false); setDraft(null); setBaseline(null); setAdoptedFrom(null); setEngineEdit(undefined);
    await data.reload();
  };
  const changeEngine = (engine: VoiceEngine | null) => {
    // AI auto has no Save setup: the choice applies at once, like the mode switch.
    if (aiAuto) void run(async () => { await putSourceVoiceEngine(api, project.id, sourceId, engine); await data.reload(); });
    else setEngineEdit(engine);
  };
  const saveReference = () => run(async () => {
    if (!pendingReference.file || !pendingReference.transcript.trim()) return;
    const reference = await uploadSourceVoiceReference(
      api, project.id, sourceId, editor.editor_revision,
      pendingReference.file, pendingReference.transcript,
    );
    const next = { ...draft, localization_settings: reference.localization_settings };
    setDraft(next); setBaseline(next);
    setPendingReference({ file: null, transcript: "" });
    await data.reload();
    setNotice("Đã lưu giọng mẫu cho video.");
    notify("Đã lưu giọng mẫu cho video.");
  });
  const selectLibraryReference = (presetId: string) => run(async () => {
    const preset = presets.data?.find((p) => p.id === presetId);
    const assetId = preset?.voice?.reference_asset_id;
    if (!preset || !assetId) return;
    const assets = await listPresetAssets(api, presetId);
    const asset = assets.find((a) => a.id === assetId && a.kind === "voice_reference");
    if (!asset?.transcript || asset.needs_replacement) throw new Error("Giọng mẫu này cần thay. Mở Presets để cập nhật audio 3–15 giây và lời nói.");
    const blob = await fetchPresetAssetBlob(api, presetId, assetId);
    setPendingReference({ file: new File([blob], `${preset.name}.wav`, { type: blob.type || "audio/wav" }), transcript: asset.transcript });
    setSelectedLibraryId(presetId);
  });
  // The engine that will actually voice this video, for the readiness text.
  const appliedEngine = engineChoice ?? settingsEngine ?? detail.effective_voice_engine;
  const engineField = cloneVoice ? <VoiceEngineField value={engineChoice} settingsEngine={settingsEngine} applied={appliedEngine}
    engines={voiceEngines.data ?? null} busy={busy} onChange={changeEngine} /> : null;
  const clear = () => run(async () => {
    await clearSourceVoiceReference(api, project.id, sourceId, editor.editor_revision);
    await data.reload();
  });
  const saveAsPreset = (name: string) => run(async () => {
    const created = await createPreset(api, presetFromDraft(name, draft, detail));
    await presets.reload();
    setNotice(`Preset “${created.name}” saved.`);
  });

  return <>{startDialog && <PipelineStartDialog pending={busy} onClose={() => setStartDialog(false)} onStart={(until) => void start(until)} />}<FramePicker projectId={project.id} thumbnailArtifactId={detail.thumbnail_artifact_id} videoArtifactId={detail.proxy_artifact_id ?? detail.source_artifact_id}
    width={source.width ?? null} height={source.height ?? null} controlsInChildren>
    {(frame, frameControls) => <VideoSetupPage
      title={source.title ?? source.source_ref}
      frame={frame}
      draft={draft}
      onChange={setDraft}
      onSave={() => void save()}
      onStart={() => setStartDialog(true)}
      busy={busy || source.source_status !== "downloaded"}
      dirty={dirty}
      canStart={startable}
      mode={mode}
      modePicker={<WorkflowModePicker mode={detail.workflow_mode} effectiveMode={mode} defaultMode={workflowDefaults.data?.default_mode ?? null}
        note={noteText} busy={busy || source.source_status !== "downloaded"} onModeChange={(m) => void changeMode(m)} onNoteChange={setNoteEdit}
        action={mode === "manual" ? null : <>
          {aiRunning && <p className="setup-ai-running" role="status">AI đang chạy video này. <Link className="text-link" to={paths.editor(project.id, sourceId)}>Xem tiến độ ở Editor</Link></p>}
          <button type="button" className="button primary" disabled={busy || source.source_status !== "downloaded" || !!conflict || !startable || (!aiAuto && dirty)}
            onClick={() => void start("preview_rendered")}><Icon name="play" size={15} />Bắt đầu</button></>} />}
      aiEngine={aiAuto ? <VoicePanel projectId={project.id} settings={draft.localization_settings} providers={providers.data ?? null}
        engineField={engineField} busy={busy} locked={false} pending={pendingReference} onPending={setPendingReference}
        onChange={(s) => setDraft({ ...draft, localization_settings: s })} onClear={clear} onSaveReference={() => void saveReference()}
        libraryPresets={presets.data ?? null} selectedLibraryId={selectedLibraryId ?? libraryMatch.data} onSelectLibrary={(id) => void selectLibraryReference(id)} /> : null}
      aiChosen={aiAuto ? <AIChosenSettings draft={draft} detail={detail} busy={busy} onSwitch={() => void changeMode("ai_review")} /> : null}
      statusLabel={aiRunning ? SETUP_STATUS_LABEL.processing : SETUP_STATUS_LABEL[detail.setup_status]}
      conflict={conflict ? <div className="warn-banner" role="alert"><span>This video was changed elsewhere. Reload to continue (your unsaved changes are discarded).</span>
        <button type="button" className="button secondary" onClick={() => void reloadDiscarding()}>Reload</button></div> : null}
      error={<ErrorBanner error={error} onDismiss={() => setError(null)} />}
      notice={notice ? <div className="setup-notice" role="status"><span>{notice}</span>
        <Link className="text-link" to={paths.editor(project.id, sourceId)}>Open editor</Link></div> : null}
      frameControls={frameControls}
      startLabel={detail.setup_status === "failed" ? "Start new pipeline" : "Start pipeline"}
      statusNotes={<>{referenceMissing && <p className="field-error">Add and save a reference voice (clip + what it says) before starting local voice cloning.</p>}
        {currentJob && liveJob && ["queued", "running"].includes(liveJob.state) && <JobProgress label={`${jobKindLabel(currentJob.kind)} · ${liveJob.state === "queued" ? "Queued" : liveJob.step}`} progress={liveJob.state === "running" ? liveJob.progress : null} startedAt={liveJob.startedAt} action={<JobActions projectId={project.id} jobId={currentJob.id} state={liveJob.state} cancelOnly onChanged={() => void data.reload()} />} />}
        {retryable && <p className="field-help">A step failed. Retry it to keep the work already done, or start a new pipeline.</p>}</>}
      retryAction={retryable && detail.review.job_id && detail.review.job_state ? <JobActions projectId={project.id} jobId={detail.review.job_id} state={detail.review.job_state} errorCode={detail.review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN") ? "PROVIDER_OUTCOME_UNKNOWN" : detail.current_job?.error_code} onChanged={() => void data.reload()} /> : null}
      voicePanel={<VoicePanel projectId={project.id} settings={draft.localization_settings} providers={providers.data ?? null} engineField={engineField} busy={busy}
        locked={draftDirty} pending={pendingReference} onPending={setPendingReference} onChange={(s) => setDraft({ ...draft, localization_settings: s })} onClear={clear}
        libraryPresets={presets.data ?? null} selectedLibraryId={selectedLibraryId ?? libraryMatch.data} onSelectLibrary={(id) => void selectLibraryReference(id)} />}
      presetMenu={<PresetMenu presets={presets.data ?? null} busy={busy}
        onApply={(p) => setDraft(applyPreset(draft, p))} onSaveAs={(n) => void saveAsPreset(n)} />}
    />}
  </FramePicker></>;
}
