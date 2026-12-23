import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Link, useParams } from "react-router";
import { paths } from "@/app/paths";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { ModelState, SourceDetail } from "@/lib/api/types";
import { formatBytes } from "@/lib/format";
import { useResource, toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { FieldErrors } from "@/lib/ui/FieldErrors";
import { FramePicker } from "@/lib/ui/FramePicker";
import { RegionEditor } from "@/lib/ui/RegionEditor";
import { useCurrentProject } from "@/features/projects/project-store";
import { cancelJob } from "@/features/jobs/api";
import { jobStateLabel } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore } from "@/features/jobs/sync-store";
import { listModels } from "@/features/settings/api";
import { activateExtraction, getSource, saveExtractionConfig, startExtraction } from "./api";
import { formFromConfig, sameForm, validateExtractionForm, withDefaultModels, type ExtractionFormValue } from "./extraction-form";
import { Icon } from "@/lib/ui/Icon";
import { WorkspaceActions } from "./SourceLayout";
import { JobProgress } from "@/lib/ui/JobProgress";

const ACTIVE = new Set(["queued", "running"]);
function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return <div className="field"><label className="form-label" htmlFor={id}>{label}</label>{children(id)}</div>;
}
function modelLabel(m: ModelState): string {
  const base = `${m.model_id} (${m.backend} ${m.version}, ${formatBytes(m.size_bytes)})`;
  return m.status === "installed" ? base : `${base} — install in Settings`;
}
function stripBody(fe: Record<string, string[]>): Record<string, string[]> {
  return Object.fromEntries(Object.entries(fe).map(([k, v]) => [k.replace(/^body\./, ""), v]));
}

export function ExtractionSetupPage() {
  const { sourceId = "" } = useParams();
  const t = useT();
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const data = useResource(async () => {
    const [detail, models] = await Promise.all([getSource(api, project.id, sourceId), listModels(api)]);
    return { detail, models };
  }, [api, project.id, sourceId, generation]);
  const [form, setForm] = useState<ExtractionFormValue | null>(null);
  const [baseline, setBaseline] = useState<ExtractionFormValue | null>(null);
  const [adoptedFrom, setAdoptedFrom] = useState<SourceDetail | null>(null);
  const [savedRevision, setSavedRevision] = useState<number | null>(null);
  const [serverErrors, setServerErrors] = useState<Record<string, string[]>>({});
  const [conflict, setConflict] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [startedJob, setStartedJob] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  // Adopt each freshly loaded source detail as the saved baseline. A conflict reload never overwrites the draft.
  const detail = data.data?.detail ?? null;
  const models = data.data?.models ?? [];
  if (detail && detail !== adoptedFrom) {
    const saved = withDefaultModels(formFromConfig(detail.extraction_config ?? null), models);
    setAdoptedFrom(detail);
    setBaseline(saved);
    setSavedRevision(detail.extraction_config?.revision ?? null);
    // Keep an unsaved draft; replace the form only when it still equals the previous baseline.
    if (!form || !baseline || sameForm(form, baseline)) setForm(saved);
  }

  const extractJobs = (detail?.jobs ?? []).filter((j) => j.kind === "extract");
  const storeJobs = useSyncStore((s) => s.jobs);
  const runningExtract = extractJobs.some((j) => ACTIVE.has(storeJobs[j.id]?.state ?? j.state));
  const trackedJobId = startedJob ?? extractJobs.find((j) => ACTIVE.has(j.state))?.id ?? null;
  const started = useJob(trackedJobId, extractJobs.find((j) => j.id === trackedJobId) ?? null);
  const startedRunning = started ? ACTIVE.has(started.state) || started.state === "created" : false;
  const reloadedJob = useRef<string | null>(null);
  const reloadSource = data.reload;
  useEffect(() => {
    if (!trackedJobId || !started || !["completed", "waiting_review", "failed", "cancelled"].includes(started.state)) return;
    const key = `${trackedJobId}:${started.revision}`;
    if (reloadedJob.current === key) return;
    reloadedJob.current = key;
    void reloadSource();
  }, [trackedJobId, started, reloadSource]);

  if (data.error && !detail) return <ErrorBanner error={data.error} onRetry={() => void data.reload()} />;
  if (!detail || !form || !baseline) return <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Loading source…</h3></div>;

  const source = detail.source;
  const clientErrors = Object.fromEntries(Object.entries(validateExtractionForm(form, models)).map(([k, keys]) => [k, keys.map((key) => t(key))]));
  const errors = { ...serverErrors, ...clientErrors };
  const dirty = !sameForm(form, baseline) || savedRevision === null;
  const hashMissing = !source.source_hash;
  const canStart = !dirty && savedRevision !== null && !hashMissing && !runningExtract && !startedRunning && Object.keys(clientErrors).length === 0 && !busy;
  const set = <K extends keyof ExtractionFormValue>(k: K, v: ExtractionFormValue[K]) => { setForm((f) => (f ? { ...f, [k]: v } : f)); setServerErrors((e) => { const n = { ...e }; delete n[k]; return n; }); };

  async function guarded(fn: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setNotice(null);
    try { await fn(); } finally { inFlight.current = false; setBusy(false); }
  }
  const save = () => guarded(async () => {
    setServerErrors({}); setConflict(null);
    try {
      const saved = await saveExtractionConfig(api, project.id, sourceId, savedRevision, form!);
      const value = formFromConfig(saved);
      setBaseline(value); setForm(value); setSavedRevision(saved.revision);
    } catch (e) {
      const err = toApiError(e);
      if (err.code === "REVISION_CONFLICT") setConflict(typeof err.details?.current_revision === "number" ? err.details.current_revision : -1);
      else if (err.status === 422 && Object.keys(err.fieldErrors).length) setServerErrors(stripBody(err.fieldErrors));
      else setError(err);
    }
  });
  const start = () => guarded(async () => {
    try {
      const res = await startExtraction(api, project.id, sourceId, savedRevision!, source.source_hash!);
      setStartedJob(res.job_id);
    } catch (e) {
      const err = toApiError(e);
      if (err.code === "SOURCE_HASH_MISMATCH" || err.code === "REVISION_CONFLICT") { setNotice("Source or settings changed — check and start again"); await data.reload(); }
      else if (err.code === "MODEL_NOT_INSTALLED") setNotice("Install the model in Settings first");
      else if (err.code === "SOURCE_NOT_READY") setNotice("Waiting for download");
      else setError(err);
    }
  });
  const pending = detail.pending_extraction ?? null;
  const resolvePending = (action: () => Promise<unknown>) => guarded(async () => {
    try { await action(); }
    catch (e) {
      const err = toApiError(e);
      if (err.code === "REVISION_CONFLICT") setNotice("Subtitles changed — review again"); else setError(err);
    }
    await data.reload();
  });
  const regionNeeded = form.mode === "ocr" || form.mode === "hybrid";
  const modelSelect = (area: "ocr" | "asr", key: "ocr_model_id" | "asr_model_id", label: string) => <Field label={label}>{(id) =>
    <select id={id} className="form-input" value={form[key] ?? ""} aria-invalid={!!errors[key]} onChange={(e) => set(key, e.target.value || null)}>
      <option value="">Choose a model</option>
      {models.filter((m) => m.area === area).map((m) => <option key={m.model_id} value={m.model_id} disabled={m.status !== "installed"}>{modelLabel(m)}</option>)}
    </select>}</Field>;

  return <div className="editor-page extraction-workspace">
    <div className="page-heading compact"><div><h1 title={source.title ?? undefined}>{source.title ?? "Subtitle extraction"}</h1><p title={source.source_ref}>{source.source_ref}</p></div></div>
    <WorkspaceActions>
      <button type="button" className="button secondary" disabled={busy || !dirty} onClick={() => void save()}><Icon name="save" size={16} />Save settings</button>
      <button type="button" className="button primary" disabled={!canStart} onClick={() => void start()}><Icon name="play" size={15} />Start extraction</button>
    </WorkspaceActions>
    {conflict !== null && <div className="warn-banner" role="alert"><span>Settings changed elsewhere (now revision {conflict}).</span>
      <button type="button" className="button secondary" onClick={() => { setConflict(null); setForm(null); setAdoptedFrom(null); void data.reload(); }}>Reload</button></div>}
    {notice && <div className="warn-banner" role="alert"><span>{notice}</span></div>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />

    {pending && <section className="extraction-status extraction-status-pending" aria-label="Replacement review">
      <div><h2>Approve new subtitles</h2>
      <p>A new extraction is ready. Use it to replace the current subtitles, then rerun Translation and Voice.</p></div>
      <div className="heading-actions">
        <button type="button" className="button primary" disabled={busy} onClick={() => void resolvePending(() => activateExtraction(api, project.id, sourceId, pending.id, {
          expected_active_extraction_id: source.active_extraction_id ?? null, expected_editor_revision: source.editor_revision ?? 1, replace_edited: true }))}>Use new subtitles</button>
        {pending.job_id && <button type="button" className="button secondary" disabled={busy} onClick={() => void resolvePending(() => cancelJob(api, project.id, pending.job_id!))}>Keep current subtitles</button>}
      </div>
    </section>}
    {!pending && source.active_extraction_id && <section className="extraction-status" aria-label="Current subtitles">
      <span className="status-dot online" aria-hidden="true" />
      <div><h2>Current subtitles are active</h2>
      <p>No replacement approval is pending. Review text and timing in the Editor.</p></div>
      <Link className="button secondary small" to={paths.editor(project.id, sourceId)}>Review subtitles in Editor</Link>
    </section>}

    <section className="extraction-layout" aria-label="Extraction settings">
      <div className="editor-section extraction-options">
      <div className="extraction-section-heading"><h2>Extraction settings</h2><p className="field-help">Choose how to read the original subtitles.</p></div>
      <div className="field-grid extraction-fields">
        <Field label="Mode">{(id) => <select id={id} className="form-input" value={form.mode} onChange={(e) => {
          const mode = e.target.value as ExtractionFormValue["mode"];
          setForm((f) => (f ? withDefaultModels({ ...f, mode }, models) : f));
        }}><option value="embedded">Embedded subtitles</option><option value="ocr">On-screen text (OCR)</option><option value="asr">Speech (ASR)</option><option value="hybrid">OCR + speech</option></select>}</Field>
        <Field label="Sample FPS">{(id) => <input id={id} className="form-input" type="number" min={0.5} max={5} step={0.5} value={form.sample_fps} aria-invalid={!!errors.sample_fps} onChange={(e) => set("sample_fps", Number(e.target.value))} />}</Field>
        <Field label="OCR merge gap (ms)">{(id) => <input id={id} className="form-input" type="number" min={0} max={10000} step={50} value={form.ocr_merge_gap_ms} onChange={(e) => set("ocr_merge_gap_ms", Number(e.target.value))} />}</Field>
        {(form.mode === "asr" || form.mode === "hybrid") && modelSelect("asr", "asr_model_id", "ASR model")}
        {regionNeeded && modelSelect("ocr", "ocr_model_id", "OCR model")}
      </div>
      {(["sample_fps", "ocr_merge_gap_ms", "asr_model_id", "ocr_model_id", "mode"] as const).map((k) => <FieldErrors key={k} errors={errors} path={k} />)}
      {dirty && <p className="field-help">Save settings before starting</p>}
      {!dirty && hashMissing && <p className="field-help">Waiting for download</p>}
      {!dirty && (runningExtract || startedRunning) && <p className="field-help">An extraction is already running</p>}
      {started && <div role="group" aria-label="Extraction job"><span>Extraction · {jobStateLabel(started.state)}</span>
        <JobProgress label="Extraction progress" progress={started.state === "running" ? started.progress : null} detail={started.step ?? jobStateLabel(started.state)} startedAt={started.state === "running" ? started.startedAt : null} /></div>}
      </div>
      <div className="editor-section extraction-preview">
      <div className="extraction-section-heading"><h2>OCR search area</h2><p className="field-help">Where to look for burned-in captions first. RapidOCR also checks the full frame for captions that move between scenes. This area is not blurred. After extraction the subtitle box moves to where captions sit most of the time: Vietnamese shows there and only that box is blurred while captions show. Captions elsewhere stay visible. Text visible for 0.5 seconds or less is removed.</p></div>
      <FramePicker projectId={project.id} thumbnailArtifactId={detail.thumbnail_artifact_id} videoArtifactId={detail.proxy_artifact_id ?? detail.source_artifact_id}
        width={source.width ?? null} height={source.height ?? null}>
        {(frame) => <div className="extraction-frame" style={{ "--extraction-frame-ratio": frame.width / frame.height } as CSSProperties}><RegionEditor label="OCR search area" frame={frame} rects={form.region ? [{ id: "region", rect: form.region, label: "OCR search area" }] : []}
          selectedId={selected} onSelect={setSelected} onChange={(r) => set("region", r[0]?.rect ?? null)} createId={() => "region"} /></div>}
      </FramePicker>
      <FieldErrors errors={errors} path="region" />
      </div>
    </section>
  </div>;
}
