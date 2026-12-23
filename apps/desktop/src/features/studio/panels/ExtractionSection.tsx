import { useEffect, useId, useRef, useState } from "react";
import { useLocale, useT, type Locale, type T } from "@/i18n";
import { jobStateLabel, jobStepLabel } from "@/i18n/engine";
import { formatBytes } from "@/i18n/format";
import type { ApiError } from "@/lib/api/errors";
import type { ExtractionMode, ModelState } from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { fieldMessages } from "@/lib/ui/FieldErrors";
import { JobProgress } from "@/lib/ui/JobProgress";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore } from "@/features/jobs/sync-store";
import { saveExtractionConfig, startExtraction } from "@/features/sources/api";
import { needsAsr, needsOcr, validateExtractionForm, withDefaultModels } from "@/features/sources/extraction-form";
import { stableJson } from "@/features/sources/video-setup-model";
import { extractionValue, selectDirty } from "../studio-store";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector, useStudioSpec } from "../use-studio-spec";
import type { PanelAction } from "./SubtitlesPanel";

/** States in which an extraction job still runs or is about to: Start stays off so it is never queued twice. */
const ACTIVE = new Set(["created", "queued", "running"]);
const ENDED = ["completed", "waiting_review", "failed", "cancelled"];
const MODES: ExtractionMode[] = ["embedded", "ocr", "asr", "hybrid"];
const select = "h-7 w-full rounded-md border border-border-strong bg-surface px-2 text-sm text-text-body aria-invalid:border-danger disabled:opacity-50";

/** Model ids, backends and versions are engine text and are shown as received (ExtractionSetupPage.tsx:31-34). */
function modelLabel(t: T, m: ModelState, locale: Locale): string {
  const base = t("studio.subtitles.extraction.modelOption", { id: m.model_id, backend: m.backend, version: m.version, size: formatBytes(m.size_bytes, locale) });
  return m.status === "installed" ? base : t("studio.subtitles.extraction.notInstalled", { model: base });
}

/** How the original subtitles are read, and the extraction job (ExtractionSetupPage.tsx:140-193). The config is saved
 *  by the top bar's Save; the OCR area is the subtitle box on the stage, never a region of its own. */
export function ExtractionSection({ action }: { action: PanelAction }) {
  const t = useT();
  const { locale } = useLocale();
  const id = useId();
  const { api, projectId, sourceId, studio } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const models = useStudio((s) => s.models);
  const { form, savedRevision, serverErrors, conflict } = useStudio((s) => s.extraction);
  const dirty = useStudioSelector(selectDirty);
  // Like the panel fieldset: nothing is requested while a save runs, a run action starts or the AI holds the video.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  const box = useStudioSpec().subtitle_box ?? null;
  const [startedJob, setStartedJob] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const extractJobs = (detail?.jobs ?? []).filter((j) => j.kind === "extract");
  const storeJobs = useSyncStore((s) => s.jobs);
  const runningExtract = extractJobs.some((j) => ACTIVE.has(storeJobs[j.id]?.state ?? j.state));
  const trackedJobId = startedJob ?? extractJobs.find((j) => ACTIVE.has(j.state))?.id ?? null;
  const started = useJob(trackedJobId, extractJobs.find((j) => j.id === trackedJobId) ?? null);
  // The job this panel just queued counts as running until its first snapshot arrives.
  const startedRunning = started ? ACTIVE.has(started.state) : trackedJobId !== null && trackedJobId === startedJob;
  // When the tracked job ends, re-read the video once: a finished extraction can bring a replacement to review.
  const reloadedJob = useRef<string | null>(null);
  useEffect(() => {
    if (!trackedJobId || !started || !ENDED.includes(started.state)) return;
    const key = `${trackedJobId}:${started.revision}`;
    if (reloadedJob.current === key) return;
    reloadedJob.current = key;
    void studio.getState().reloadDetail();
  }, [trackedJobId, started, studio]);

  if (!detail || !form) return null;
  const source = detail.source;
  const value = extractionValue(form, box);
  const clientErrors = Object.fromEntries(Object.entries(validateExtractionForm(value, models)).map(([k, keys]) => [k, keys.map((key) => t(key))]));
  const errors: Record<string, string[]> = { ...serverErrors, ...clientErrors };
  const hashMissing = !source.source_hash;
  const blocked = studioBlocked || editorSaving || action.busy;
  const canStart = !dirty && savedRevision !== null && !hashMissing && !runningExtract && !startedRunning
    && Object.keys(clientErrors).length === 0 && !blocked;
  const ocr = needsOcr(form.mode);
  const ids = { mode: `${id}-mode`, fps: `${id}-fps`, gap: `${id}-gap`, ocrModel: `${id}-ocr-model`, asrModel: `${id}-asr-model` };

  const setMode = (mode: ExtractionMode) => {
    // ExtractionSetupPage.tsx:177-180: a mode that needs a model preselects the area's default.
    const st = studio.getState();
    const current = st.extraction.form;
    if (!current) return;
    const next = withDefaultModels({ ...current, mode }, st.models);
    st.setExtraction("mode", mode);
    if (next.ocr_model_id !== current.ocr_model_id) st.setExtraction("ocr_model_id", next.ocr_model_id);
    if (next.asr_model_id !== current.asr_model_id) st.setExtraction("asr_model_id", next.asr_model_id);
  };
  const drawBox = () => studio.getState().setUi({ boxKind: "subtitle", draw: "boxes" });
  const start = () => action.run(async () => {
    setNotice(null); setError(null);
    try {
      let revision = savedRevision!;
      // As the studio's Start does: a stored area that differs from the subtitle box (a legacy config) is written
      // first, so the extraction never reads an old area.
      const baseline = studio.getState().extraction.baseline;
      if (baseline && needsOcr(baseline.mode) && box && stableJson(baseline.region) !== stableJson(box)) {
        const saved = await saveExtractionConfig(api, projectId, sourceId, revision, extractionValue(baseline, box));
        revision = saved.revision;
        await studio.getState().reloadDetail();
      }
      const res = await startExtraction(api, projectId, sourceId, revision, source.source_hash!);
      setStartedJob(res.job_id);
    } catch (e) {
      // ExtractionSetupPage.tsx:118-129
      const err = toApiError(e);
      if (err.code === "SOURCE_HASH_MISMATCH" || err.code === "REVISION_CONFLICT") {
        setNotice(t("studio.subtitles.extraction.changed"));
        await studio.getState().reloadDetail();
      } else if (err.code === "MODEL_NOT_INSTALLED") setNotice(t("studio.errors.installModel"));
      else if (err.code === "SOURCE_NOT_READY") setNotice(t("studio.subtitles.extraction.waitingDownload"));
      else setError(err);
    }
  });
  const modelSelect = (area: "ocr" | "asr", key: "ocr_model_id" | "asr_model_id", htmlFor: string) => {
    const messages = fieldMessages(errors, key);
    return <Field label={t(area === "ocr" ? "studio.subtitles.extraction.ocrModel" : "studio.subtitles.extraction.asrModel")} htmlFor={htmlFor} error={messages}>
      <select id={htmlFor} className={select} value={form[key] ?? ""} aria-invalid={messages.length > 0}
        onChange={(e) => studio.getState().setExtraction(key, e.target.value || null)}>
        <option value="">{t("studio.subtitles.extraction.chooseModel")}</option>
        {models.filter((m) => m.area === area).map((m) =>
          <option key={m.model_id} value={m.model_id} disabled={m.status !== "installed"}>{modelLabel(t, m, locale)}</option>)}
      </select>
    </Field>;
  };
  const regionErrors = fieldMessages(errors, "region");

  return (
    <Section icon={Icons.subtitles} title={t("studio.subtitles.extraction.title")}>
      <p className="text-sm text-muted">{t("studio.subtitles.extraction.help")}</p>
      {conflict !== null && <div role="alert" className="flex flex-col items-start gap-2 rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-sm text-text-body">
        <span>{t("studio.subtitles.extraction.conflict", { revision: conflict })}</span>
        <Button type="button" variant="outline" size="sm" onClick={() => void studio.getState().reloadDiscarding("extraction")}>
          {t("studio.subtitles.extraction.reload")}
        </Button>
      </div>}
      <Field label={t("studio.subtitles.extraction.mode")} htmlFor={ids.mode} error={fieldMessages(errors, "mode")}>
        <select id={ids.mode} className={select} value={form.mode} onChange={(e) => setMode(e.target.value as ExtractionMode)}>
          {MODES.map((m) => <option key={m} value={m}>{t(`studio.subtitles.extraction.modes.${m}` as const)}</option>)}
        </select>
      </Field>
      <FieldPair>
        <Field label={t("studio.subtitles.extraction.sampleFps")} htmlFor={ids.fps} error={fieldMessages(errors, "sample_fps")}>
          <Input id={ids.fps} type="number" className="h-7" min={0.5} max={5} step={0.5} value={form.sample_fps}
            aria-invalid={fieldMessages(errors, "sample_fps").length > 0}
            onChange={(e) => studio.getState().setExtraction("sample_fps", Number(e.target.value))} />
        </Field>
        <Field label={t("studio.subtitles.extraction.mergeGap")} htmlFor={ids.gap} error={fieldMessages(errors, "ocr_merge_gap_ms")}>
          <Input id={ids.gap} type="number" className="h-7" min={0} max={10000} step={50} value={form.ocr_merge_gap_ms}
            aria-invalid={fieldMessages(errors, "ocr_merge_gap_ms").length > 0}
            onChange={(e) => studio.getState().setExtraction("ocr_merge_gap_ms", Number(e.target.value))} />
        </Field>
      </FieldPair>
      {needsAsr(form.mode) && modelSelect("asr", "asr_model_id", ids.asrModel)}
      {ocr && modelSelect("ocr", "ocr_model_id", ids.ocrModel)}
      {ocr && <div className="flex flex-col items-start gap-1.5">
        {/* The OCR area is the subtitle box (owner decision 2026-12-23): point at the stage box, never a region of its own. */}
        {regionErrors.length === 0 && box
          ? <p className="inline-flex items-center gap-1.5 text-sm font-medium text-text-strong">
              <Icons.region aria-hidden="true" className="size-3.5 text-muted" />{t("studio.subtitles.ocrAreaIsBox")}
            </p>
          : regionErrors.map((m, i) => <p key={`${i}-${m}`} role="alert" className="text-sm text-danger">{m}</p>)}
        <Button type="button" variant="outline" size="sm" disabled={blocked} onClick={drawBox}>
          <Icons.region aria-hidden="true" />{t("studio.subtitles.drawOcrArea")}
        </Button>
        <p className="text-sm text-muted">{t("studio.subtitles.ocrAreaHelp")}</p>
      </div>}
      {dirty && <p className="text-sm text-muted">{t("studio.subtitles.extraction.saveFirst")}</p>}
      {!dirty && hashMissing && <p className="text-sm text-muted">{t("studio.subtitles.extraction.waitingDownload")}</p>}
      {!dirty && (runningExtract || startedRunning) && <p className="text-sm text-muted">{t("studio.subtitles.extraction.alreadyRunning")}</p>}
      {notice && <p role="alert" className="rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-sm text-text-body">{notice}</p>}
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <div>
        <Button type="button" size="sm" disabled={!canStart} onClick={() => void start()}>
          <Icons.start aria-hidden="true" />{t("studio.subtitles.extraction.start")}
        </Button>
      </div>
      {started && <div role="group" aria-label={t("studio.subtitles.extraction.job")} className="flex flex-col gap-1">
        <span className="text-sm text-text-body">{t("studio.subtitles.extraction.jobState", { state: jobStateLabel(t, started.state) })}</span>
        <JobProgress label={t("studio.subtitles.extraction.progress")} progress={started.state === "running" ? started.progress : null}
          detail={started.step ? jobStepLabel(t, started.step) : jobStateLabel(t, started.state)}
          startedAt={started.state === "running" ? started.startedAt : null} />
      </div>}
    </Section>
  );
}
