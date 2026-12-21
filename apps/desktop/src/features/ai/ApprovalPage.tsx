import { useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useMediaUrl } from "@/lib/media-url";
import { toApiError, useResource } from "@/lib/use-resource";
import { getSource } from "@/features/sources/api";
import { useJob } from "@/features/jobs/sync-context";
import { continueAIRun, getAIRunSummary, listAIRuns, renderFinal } from "./ai-api";
import "./ai-run.css";

const entryText = (entry: Record<string, unknown>) =>
  Object.values(entry).filter((v) => v !== null && v !== "").map((v) => typeof v === "object" ? JSON.stringify(v) : String(v)).join(" — ");

/** "Duyệt": approve the AI's preview (render final) or ask the AI to keep fixing. Uses only data the engine already exposes. */
export function ApprovalPage({ api, projectId, sourceId }: { api: ApiLike; projectId: string; sourceId: string }) {
  const heading = useId();
  const noteId = useId();
  const source = useResource(() => getSource(api, projectId, sourceId), [api, projectId, sourceId]);
  const runs = useResource(() => listAIRuns(api, projectId, sourceId), [api, projectId, sourceId]);
  const last = runs.data?.runs.find((r) => r.mode !== "manual_tab"); // newest AI-mode run (engine uses the same rule)
  const runActive = !!runs.data?.runs.some((r) => !["completed", "failed", "cancelled"].includes(r.state));
  const lastId = last?.id;
  const summary = useResource(
    () => lastId ? getAIRunSummary(api, projectId, lastId) : Promise.resolve(null),
    [api, projectId, lastId],
  );
  const preview = useResource(
    () => api.get<{ dependencies: { preview_render: { artifact_id?: string | null } } }>(`/sources/${encodeURIComponent(sourceId)}/preview`, { projectId }),
    [api, projectId, sourceId],
  );
  const previewUrl = useMediaUrl(projectId, preview.data?.dependencies.preview_render.artifact_id ?? null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [renderJobId, setRenderJobId] = useState<string | null>(null);
  const renderJob = useJob(renderJobId);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const running = source.data?.workflow_status === "ai_running";
  const renderPending = !!renderJobId && (!renderJob || !["completed", "failed", "cancelled"].includes(renderJob.state));
  const sourceJobPending = !!source.data?.jobs.some((j) => ["render", "preview_render", "tts"].includes(j.kind) && ["created", "queued", "running"].includes(j.state));
  const blocked = running || runActive || renderPending || sourceJobPending;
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
    if (!detail) throw new Error("Source is not loaded");
    const result = await renderFinal(api, projectId, sourceId, detail.source.editor_revision);
    setRenderJobId(result.job_id);
    return "Đã xếp hàng render final.";
  });
  const continueRun = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await continueAIRun(api, projectId, sourceId, note.trim() || null);
      setNote("");
      // The summary follows the new run once the runs reload; refresh it now too.
      void summary.reload();
      void source.reload();
      void runs.reload();
      return "AI đang sửa tiếp.";
    });
  };

  const loadError = source.error ?? runs.error;
  if (loadError) return <ErrorBanner error={loadError} onRetry={() => { void source.reload(); void runs.reload(); }} />;
  if (!source.data || !runs.data) return <p role="status">Đang tải…</p>;
  const issues = last?.issues ?? [];
  const reviews = summary.data?.reviews ?? [];
  return <section className="ai-approval" aria-labelledby={heading}>
    <h2 id={heading}>Duyệt kết quả AI</h2>
    <div className="ai-approval-grid">
      <div className="ai-approval-preview">
        <h3>Preview video</h3>
        {previewUrl
          ? <video data-testid="approval-preview" src={previewUrl} controls />
          : <p className="muted">Chưa có bản preview đã render.</p>}
      </div>
      <div className="ai-approval-details">
    <div className="ai-approval-summary">
      <h3>Tóm tắt của AI</h3>
      {last ? <>
        {summary.error
          ? <div role="alert" className="field-error">Không tải được tóm tắt của AI. <button type="button" className="button secondary small" onClick={() => void summary.reload()}>Thử lại</button></div>
          : !summary.data
            ? <p role="status" className="muted">Đang tải tóm tắt…</p>
            : <>
              <p>Thay đổi của AI: {summary.data.cues_changed} câu</p>
              <p>Đã dịch: {summary.data.cues_translated} câu</p>
              <p>Giọng đã chọn: {summary.data.voice_chosen ?? "chưa chọn"}</p>
            </>}
        <p>Lần chạy: {last.state} ({last.step})</p>
        {reviews.length > 0 && <ul>{reviews.map((r) => <li key={r.scope}><strong>{r.scope}</strong>: {r.outcome} <span>{r.summary}</span></li>)}</ul>}
      </> : <p className="muted">Chưa có lần chạy AI nào.</p>}
    </div>
    <div className="ai-approval-issues">
      <h3>Vấn đề còn mở</h3>
      {issues.length > 0 ? <ul>{issues.map((issue, i) => <li key={i}>{entryText(issue)}</li>)}</ul> : <p className="muted">Không có.</p>}
    </div>
    {error && <ErrorBanner error={error} />}
    {message && <p role="status">{message}</p>}
    <div className="section-actions">
      <button type="button" className="button primary" disabled={busy || blocked || !previewUrl} onClick={finalRender}>Render final</button>
      {!blocked && !previewUrl && <p className="muted">Render final mở khi đã có bản preview để bạn xem.</p>}
    </div>
    <form className="ai-approval-continue" onSubmit={continueRun}>
      <label htmlFor={noteId}>Ghi chú cho AI</label>
      <textarea id={noteId} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
      <button type="submit" className="button secondary" disabled={busy || blocked}>Yêu cầu AI sửa tiếp</button>
      {(running || runActive) && <p className="muted">Lần chạy AI hiện tại cần được tiếp tục hoặc hủy trước (mở tab AI Workflow trong <Link to={paths.editor(projectId, sourceId)}>Editor</Link>).</p>}
      {(renderPending || sourceJobPending) && <p role="status">Video đang được xử lý. Bạn có thể xem preview hiện có trong lúc chờ.</p>}
    </form>
      </div>
    </div>
  </section>;
}
