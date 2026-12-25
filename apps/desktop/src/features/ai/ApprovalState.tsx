import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { engineText } from "@/i18n/engine";
import { attentionLabel } from "@/features/jobs/states";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useMediaUrl } from "@/lib/media-url";
import { toApiError, useResource } from "@/lib/use-resource";
import { translate, useT, type MessageKey } from "@/i18n";
import { Section } from "@/components/app/Section";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { getSource } from "@/features/sources/api";
import { useJob } from "@/features/jobs/sync-context";
import { continueAIRun, getAIRunSummary, listAIRuns, renderFinal } from "./ai-api";
import { runStateLabel } from "./run-state";

const entryText = (entry: Record<string, unknown>) =>
  Object.values(entry).filter((v) => v !== null && v !== "").map((v) => typeof v === "object" ? JSON.stringify(v) : String(v)).join(" — ");
const SUBHEADING = "m-0 text-sm font-semibold text-text-strong";

/** Approve the AI's preview (render final) or ask the AI to keep fixing. Uses only data the engine already exposes. */
export function ApprovalState({ api, projectId, sourceId, note, onNoteChange, revision = null, blockReason = null, voiceAction = null, working = false, onRunStarted }: {
  api: ApiLike; projectId: string; sourceId: string;
  /** What to tell the AI. The owner keeps it, so it survives leaving this screen. */
  note: string; onNoteChange(note: string): void;
  /** The video's saved revision: a new one (the user saved an edit here) re-reads the video and its preview. */
  revision?: number | null;
  /** Why nothing may start from this screen yet (unsaved edits). */
  blockReason?: MessageKey | null;
  /** The button that makes the voice again, given when the studio last saw a voice that does not match the subtitles.
   *  The render waits for it, unless the preview read here already has a current voice (the AI just finished). */
  voiceAction?: ReactNode;
  /** The studio is making the voice or the video: nothing else may start until it ends. */
  working?: boolean;
  /** Called once "Ask AI to keep fixing" has started a new run, so the owner can re-read the video. */
  onRunStarted?(): void;
}) {
  const t = useT();
  const noteId = useId();
  const source = useResource(() => getSource(api, projectId, sourceId), [api, projectId, sourceId, revision]);
  const runs = useResource(() => listAIRuns(api, projectId, sourceId), [api, projectId, sourceId]);
  const last = runs.data?.runs.find((r) => r.mode !== "manual_tab"); // newest AI-mode run (engine uses the same rule)
  const runActive = !!runs.data?.runs.some((r) => !["completed", "failed", "cancelled"].includes(r.state));
  const lastId = last?.id;
  const summary = useResource(
    () => lastId ? getAIRunSummary(api, projectId, lastId) : Promise.resolve(null),
    [api, projectId, lastId],
  );
  const preview = useResource(
    () => api.get<{ dependencies: { preview_render: { artifact_id?: string | null; state?: string }; voice_track?: { state?: string } } }>(`/sources/${encodeURIComponent(sourceId)}/preview`, { projectId }),
    [api, projectId, sourceId, revision],
  );
  const previewUrl = useMediaUrl(projectId, preview.data?.dependencies.preview_render.artifact_id ?? null);
  const voiceNeeded = !!voiceAction && preview.data?.dependencies.voice_track?.state !== "current";
  const previewStale = preview.data?.dependencies.preview_render.state === "stale";
  const [busy, setBusy] = useState(false);
  const [renderJobId, setRenderJobId] = useState<string | null>(null);
  const renderJob = useJob(renderJobId);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const running = source.data?.workflow_status === "ai_running";
  const renderFailed = renderJob?.state === "failed" ? renderJob : null;
  const renderPending = !!renderJobId && (!renderJob || !["completed", "failed", "cancelled"].includes(renderJob.state));
  const sourceJobPending = !!source.data?.jobs.some((j) => ["render", "preview_render", "tts"].includes(j.kind) && ["created", "queued", "running"].includes(j.state));
  const blocked = working || running || runActive || renderPending || sourceJobPending;
  const polling = running || renderPending || sourceJobPending || !!runs.data?.runs.some((r) =>
    ["queued", "running", "waiting_media", "waiting_job"].includes(r.state));
  const reloadSource = source.reload;
  const reloadRuns = runs.reload;
  const reloadSummary = summary.reload;
  const reloadPreview = preview.reload;
  useEffect(() => {
    if (!polling) return;
    let stopped = false;
    const refresh = async () => {
      await Promise.all([reloadSource(), reloadRuns(), reloadSummary(), reloadPreview()]);
      if (!stopped) timer = window.setTimeout(() => void refresh(), 2000);
    };
    let timer = window.setTimeout(() => void refresh(), 2000);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [polling, reloadSource, reloadRuns, reloadSummary, reloadPreview]);
  // A voice made in the studio leaves the revision as it is: read the video and its preview again when it ends.
  const wasWorking = useRef(working);
  useEffect(() => {
    if (wasWorking.current && !working) { void reloadSource(); void reloadPreview(); }
    wasWorking.current = working;
  }, [working, reloadSource, reloadPreview]);

  async function act(action: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setMessage(await action());
    } catch (e) {
      setError(toApiError(e));
    } finally {
      setBusy(false);
    }
  }
  const finalRender = () => void act(async () => {
    const detail = source.data;
    if (!detail) throw new Error(translate("studio.approval.notLoaded"));
    const result = await renderFinal(api, projectId, sourceId, detail.source.editor_revision);
    setRenderJobId(result.job_id);
    return translate("studio.approval.renderQueued");
  });
  const continueRun = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await continueAIRun(api, projectId, sourceId, note.trim() || null);
      onNoteChange("");
      // The summary follows the new run once the runs reload; refresh it now too.
      void summary.reload();
      void source.reload();
      void runs.reload();
      onRunStarted?.();
      return translate("studio.approval.continued");
    });
  };

  const loadError = source.error ?? runs.error;
  const issues = last?.issues ?? [];
  const reviews = summary.data?.reviews ?? [];
  let body;
  if (loadError) body = <ErrorBanner error={loadError} onRetry={() => { void source.reload(); void runs.reload(); }} />;
  else if (!source.data || !runs.data) body = <p role="status" className="m-0 text-sm text-muted">{t("common.loading")}</p>;
  else body = <div className="grid gap-4 lg:grid-cols-5">
    <div className="flex min-w-0 flex-col gap-2 lg:col-span-3">
      <h3 className={SUBHEADING}>{t("studio.approval.preview")}</h3>
      {previewUrl
        ? <video data-testid="approval-preview" className="block h-96 w-full rounded-md bg-black object-contain xl:h-120 2xl:h-160" src={previewUrl} controls />
        : <p className="m-0 text-sm text-muted">{t("studio.approval.noPreview")}</p>}
    </div>
    <div className="flex min-w-0 flex-col gap-4 lg:col-span-2">
    <div className="flex flex-col gap-1.5 text-sm text-text-body">
      <h3 className={SUBHEADING}>{t("studio.approval.summary")}</h3>
      {last ? <>
        {summary.error
          ? <div role="alert" className="flex flex-wrap items-center gap-2 text-danger">
            {t("studio.approval.summaryError")}
            <Button type="button" variant="outline" size="sm" onClick={() => void summary.reload()}>{t("common.retry")}</Button>
          </div>
          : !summary.data
            ? <p role="status" className="m-0 text-muted">{t("studio.approval.summaryLoading")}</p>
            : <>
              <p className="m-0">{t.plural("studio.approval.cuesChanged", summary.data.cues_changed)}</p>
              <p className="m-0">{t.plural("studio.approval.cuesTranslated", summary.data.cues_translated)}</p>
              <p className="m-0">{t("studio.approval.voiceChosen", { voice: summary.data.voice_chosen ?? t("studio.approval.voiceNone") })}</p>
            </>}
        <p className="m-0">{t("studio.approval.run", { state: runStateLabel(t, last.state), step: last.step })}</p>
        {reviews.length > 0 && <ul className="m-0 flex flex-col gap-1 pl-4">{reviews.map((r) => <li key={r.scope}>
          <strong className="font-semibold">{r.scope}</strong>: {r.outcome} <span>{r.summary}</span>
        </li>)}</ul>}
      </> : <p className="m-0 text-muted">{t("studio.approval.noRuns")}</p>}
    </div>
    <div className="flex flex-col gap-1.5 text-sm text-text-body">
      <h3 className={SUBHEADING}>{t("studio.approval.issues")}</h3>
      {issues.length > 0 ? <ul className="m-0 flex flex-col gap-1 pl-4">{issues.map((issue, i) => <li key={i} className="break-words">{entryText(issue)}</li>)}</ul>
        : <p className="m-0 text-muted">{t("studio.approval.noIssues")}</p>}
    </div>
    {error && <ErrorBanner error={error} />}
    {renderFailed && <p role="alert" className="m-0 text-sm text-danger wrap-anywhere">{t("studio.approval.renderFailed", {
      reason: renderFailed.job?.error_detail ? engineText(t, renderFailed.job.error_detail) : attentionLabel(renderFailed.job?.error_code ?? "failed"),
    })}</p>}
    {message && !renderFailed && <p role="status" className="m-0 text-sm text-text-body">{message}</p>}
    <div className="flex flex-col items-start gap-1.5">
      {!blocked && source.data.workflow_status === "none" && <p role="status" className="m-0 text-sm text-ok">{t("studio.approval.finalDone")}</p>}
      <Button type="button" disabled={busy || blocked || !!blockReason || voiceNeeded || !previewUrl} onClick={finalRender}>
        <Icons.render aria-hidden="true" />{t("studio.approval.renderFinal")}
      </Button>
      {blockReason && <p role="status" className="m-0 text-sm text-warn">{t(blockReason)}</p>}
      {!blockReason && voiceNeeded && <>
        <p role="status" className="m-0 text-sm text-warn">{t("studio.approval.voiceOld")}</p>
        {/* Never alongside a request sent from this screen: a new AI run would make that voice useless. */}
        <fieldset disabled={busy || blocked} className="m-0 min-w-0 border-0 p-0">{voiceAction}</fieldset>
      </>}
      {!blocked && !blockReason && !voiceNeeded && previewUrl && previewStale && <p className="m-0 text-sm text-muted">{t("studio.approval.previewStale")}</p>}
      {!blocked && !previewUrl && <p className="m-0 text-sm text-muted">{t("studio.approval.renderHint")}</p>}
    </div>
    <form className="flex flex-col items-start gap-2" onSubmit={continueRun}>
      <div className="w-full">
        <Field label={t("studio.approval.note")} htmlFor={noteId}>
          <Textarea id={noteId} value={note} maxLength={2000} onChange={(e) => onNoteChange(e.target.value)} />
        </Field>
      </div>
      <Button type="submit" variant="outline" disabled={busy || blocked || !!blockReason}>{t("studio.approval.askAI")}</Button>
      {(running || runActive) && <p className="m-0 text-sm text-muted">{t("studio.approval.runActive")}</p>}
      {(renderPending || sourceJobPending) && <p role="status" className="m-0 text-sm text-muted">{t("studio.approval.processing")}</p>}
    </form>
    </div>
  </div>;
  return <Section icon={Icons.approve} title={t("studio.approval.title")}>{body}</Section>;
}
