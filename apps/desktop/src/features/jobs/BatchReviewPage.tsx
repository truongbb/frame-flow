import { useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { LoadingState } from "@/components/app/LoadingState";
import { PageHeader } from "@/components/app/PageHeader";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useLocale, useT, type T } from "@/i18n";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { RenderReadyResponse } from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useCurrentProject } from "@/features/projects/project-store";
import { fromEnvelope, type BatchRouteState } from "@/features/sources/batch-route-state";
import { intakeOutcomeDetail, intakeOutcomeLabel } from "@/features/sources/intake-rows";
import { startReady } from "@/features/sources/api";
import { renderReady, startBatch } from "./api";
import { attentionLabel } from "./states";
import { useBatch, useSync, useSyncStatus } from "./sync-context";
import { BatchSources } from "@/features/sources/BatchSources";
import { batchStatusLabel, batchStatusTone } from "./status-tones";
import { PipelineStartDialog, type PipelineUntil } from "@/features/sources/PipelineStartDialog";
import { DeleteWorkspaceButton } from "@/features/projects/DeleteWorkspaceButton";
import { paths } from "@/app/paths";

const STAT_TONES = {
  accent: "bg-accent-tint text-accent-strong",
  info: "bg-info-bg text-info",
  ok: "bg-ok-bg text-ok",
  danger: "bg-danger-bg text-danger",
} as const;

function StatTile({ icon: Icon, tone, value, label }: { icon: LucideIcon; tone: keyof typeof STAT_TONES; value: string; label: string }) {
  return <div role="group" aria-label={label} className="flex items-center gap-3 rounded-lg border border-border bg-surface p-4">
    <span aria-hidden="true" className={`flex size-9 shrink-0 items-center justify-center rounded-md ${STAT_TONES[tone]}`}><Icon className="size-4" /></span>
    <span className="flex min-w-0 flex-col">
      <strong className="text-xl font-semibold text-text-strong tabular-nums">{value}</strong>
      <span className="truncate text-sm text-muted">{label}</span>
    </span>
  </div>;
}

type Result = RenderReadyResponse["results"][number];

function resultText(t: T, r: Result): string {
  if (r.error_code === "DEPENDENCIES_STALE") return t.plural("batch.review.staleItems", r.affected_ids.length);
  if (r.error_code) return t("batch.review.notRendered", { reason: attentionLabel(r.error_code) });
  return r.job_id ? t("batch.review.rendering") : t("batch.review.notRenderedPlain");
}

function skippedReason(t: T, reason: string): string {
  if (reason === "failed_import") return t("batch.review.skippedFailedImport");
  if (reason === "already_running") return t("batch.review.skippedAlreadyRunning");
  return reason;
}

export function BatchReviewPage() {
  const { batchId = "" } = useParams();
  return <BatchReviewContent key={batchId} />;
}

function BatchReviewContent() {
  const t = useT();
  const { locale } = useLocale();
  const number = useMemo(() => new Intl.NumberFormat(locale), [locale]);
  const navigate = useNavigate();
  const { batchId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const engine = useSync();
  const status = useSyncStatus();
  const routeState = (useLocation().state ?? {}) as BatchRouteState;
  const entry = useBatch(batchId);
  const [results, setResults] = useState<Record<string, Result>>({});
  const [busy, setBusy] = useState(false);
  const [startDialog, setStartDialog] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [startError, setStartError] = useState<ApiError | null>(() => (routeState.startError ? fromEnvelope(routeState.startError) : null));
  const view = entry?.view;
  const readyCount = useMemo(() => view?.sources.filter((s) => s.review.state === "ready").length ?? 0, [view]);
  const startableCount = useMemo(() => view?.sources.filter((s) => s.setup_status === "ready_to_start").length ?? 0, [view]);
  // Counts, not text, so a locale switch re-translates the notice.
  const [startNotice, setStartNotice] = useState<{ started: number; failed: number } | null>(null);

  async function startAllReady(until: PipelineUntil) {
    if (inFlight.current || startableCount === 0) return;
    inFlight.current = true; setBusy(true); setError(null); setStartNotice(null);
    try {
      const response = await startReady(api, project.id, batchId, { until });
      setStartDialog(false);
      const started = response.results.filter((r) => r.started).length;
      const failed = response.results.filter((r) => r.error_code).length;
      setStartNotice({ started, failed });
      await engine.refetchBatch(batchId).catch(() => undefined);
    } catch (e) {
      // Close the dialog so the error banner under it is visible.
      setStartDialog(false); setError(toApiError(e));
    }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function renderAll() {
    if (inFlight.current || readyCount === 0) return;
    inFlight.current = true; setBusy(true); setError(null);
    try {
      const response = await renderReady(api, project.id, batchId);
      setResults(Object.fromEntries(response.results.map((r) => [r.source_id, r])));
      await engine.refetchBatch(batchId).catch(() => undefined);
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setBusy(false); }
  }
  async function retryStart() {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true);
    try { await startBatch(api, project.id, batchId, { downloadOnly: true }); setStartError(null); }
    catch (e) {
      const err = toApiError(e);
      if (err.code === "INVALID_STATE_TRANSITION") setStartError(null); else setStartError(err);
    } finally {
      await engine.refetchBatch(batchId).catch(() => undefined);
      inFlight.current = false; setBusy(false);
    }
  }

  const importIssues = (routeState.intakeItems ?? []).filter((i) => i.outcome !== "created");
  const skipped = routeState.startResult?.skipped ?? [];
  const b = view?.batch;
  const batchName = b?.name || t("batch.review.fallbackName");
  const noticeText = startNotice && (startNotice.failed
    ? t.plural("batch.review.startedWithFailures", startNotice.started, { count: startNotice.started, failed: number.format(startNotice.failed) })
    : t.plural("batch.review.started", startNotice.started, { count: startNotice.started }));
  return <div className="flex flex-col gap-6">
    {startDialog && <PipelineStartDialog pending={busy} onClose={() => setStartDialog(false)} onStart={(until) => void startAllReady(until)} />}
    <div className="flex flex-col gap-2">
      <PageHeader
        title={batchName}
        actions={<>
          {b && <DeleteWorkspaceButton kind="batch" id={batchId} projectId={project.id} name={batchName} onDeleted={() => navigate(paths.project(project.id))} />}
          <Button type="button" variant="outline" disabled={startableCount === 0 || busy} onClick={() => setStartDialog(true)}>
            <Icons.start aria-hidden="true" />{t("batch.review.startAll", { count: number.format(startableCount) })}
          </Button>
          <Button type="button" disabled={readyCount === 0 || busy} onClick={() => void renderAll()}>
            <Icons.render aria-hidden="true" />{t("batch.review.renderAll", { count: number.format(readyCount) })}
          </Button>
        </>}
      />
      {/* PageHeader's description is text only, so the status badge and preset sit in their own line under it. */}
      {b && <div className="flex flex-wrap items-center gap-2 text-base text-muted">
        <StatusBadge tone={batchStatusTone(b.status)}>{batchStatusLabel(b.status)}</StatusBadge>
        {b.applied_preset?.name ? <span>{t("batch.review.preset", { name: b.applied_preset.name })}</span> : null}
      </div>}
    </div>
    {startNotice && <p role="status" className={`rounded-lg border px-4 py-3 text-base text-text ${startNotice.failed ? "border-warn-border bg-warn-bg" : "border-ok-border bg-ok-bg"}`}>{noticeText}</p>}
    <ErrorBanner error={startError}>
      {startError && <div><Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void retryStart()}>
        <Icons.retry aria-hidden="true" />{t("batch.review.retryStart")}
      </Button></div>}
    </ErrorBanner>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {status === "error" && engine.error && <ErrorBanner error={"status" in engine.error ? engine.error : toApiError(new Error(engine.error.message))} />}
    {(importIssues.length > 0 || skipped.length > 0) && <Section icon={Icons.info} title={t("batch.review.importResults")}>
      <ul className="m-0 flex list-none flex-col gap-1 p-0 text-base">
        {importIssues.map((i) => {
          const detail = intakeOutcomeDetail(i);
          return <li key={`i${i.index}`} className="flex flex-col">
            <span>{t("batch.review.importRow", { row: i.index + 1, outcome: intakeOutcomeLabel(i) })}</span>
            {detail && <span className="text-xs break-words text-muted">{detail}</span>}
          </li>;
        })}
        {skipped.map((s) => <li key={`s${s.source_id}`}>{t("batch.review.notStarted", { id: s.source_id, reason: skippedReason(t, s.reason) })}</li>)}
      </ul>
    </Section>}
    {!view && <LoadingState label={t("batch.review.loading")} />}
    {view && <>
      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label={t("batch.review.summary")}>
        <StatTile icon={Icons.video} tone="accent" value={number.format(view.sources.length)} label={t("batch.review.statVideos")} />
        <StatTile icon={Icons.duration} tone="info" value={number.format(view.sources.filter((s) => s.setup_status === "processing" || s.setup_status === "downloading").length)} label={t("batch.review.statProcessing")} />
        <StatTile icon={Icons.start} tone="ok" value={number.format(readyCount)} label={t("batch.review.statReady")} />
        <StatTile icon={Icons.warning} tone="danger" value={number.format(view.sources.filter((s) => s.setup_status === "failed").length)} label={t("batch.review.statRetry")} />
      </section>
      {b && <section className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-4" aria-label={t("batch.review.progress")}>
        <div className="flex flex-wrap items-center justify-between gap-2 text-base">
          <span className="font-medium text-text-strong">{t("batch.review.pipelineOutcomes")}</span>
          <span className="text-muted tabular-nums">{t("batch.review.outcomes", { completed: number.format(b.completed_count), failed: number.format(b.failed_count), total: number.format(b.input_count) })}</span>
        </div>
        <div className="flex h-2 overflow-hidden rounded-sm bg-surface-3" role="progressbar" aria-label={t("batch.review.completion")} aria-valuemin={0} aria-valuemax={Math.max(b.input_count, 1)} aria-valuenow={b.completed_count + b.failed_count}>
          <span className="h-full bg-ok" style={{ width: `${(b.completed_count / Math.max(b.input_count, 1)) * 100}%` }} />
          <span className="h-full bg-danger" style={{ width: `${(b.failed_count / Math.max(b.input_count, 1)) * 100}%` }} />
        </div>
      </section>}
      {Object.keys(results).length > 0 && <div className="flex flex-col gap-1">
        {Object.entries(results).map(([id, r]) => <p key={id} role="status" className={r.error_code ? "text-base text-danger" : "text-base text-ok"}>
          {t("batch.review.result", { title: view.sources.find((s) => s.source.id === id)?.source.title ?? t("batch.review.resultFallbackTitle"), result: resultText(t, r) })}
        </p>)}
      </div>}
      <BatchSources key={`${project.id}:${batchId}`} projectId={project.id} batchId={batchId} />
    </>}
  </div>;
}
