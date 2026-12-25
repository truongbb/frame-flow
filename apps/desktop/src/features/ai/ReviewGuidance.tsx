import type { EditorState } from "@/lib/api/types";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { engineText } from "@/i18n/engine";
import type { AIRun } from "./ai-api";
import { countIssues, pendingChecks, reportedProblems } from "./pending-checks";

export function ReviewGuidance({ run, editorState, onReviewSubtitles, onListenAudio }: {
  run: AIRun;
  editorState?: EditorState;
  onReviewSubtitles?(): void;
  onListenAudio?(): void;
}) {
  const t = useT();
  if (run.state !== "waiting_review" || ["request_unknown", "tool_unknown", "connection_failed"].includes(run.step)) return null;
  const segments = editorState?.segments ?? [];
  const stale = segments.filter((s) => ["stale", "context_stale"].includes(s.translation_status));
  const approved = segments.length > 0 && segments.every((s) => s.review_status === "approved");
  const missing = segments.filter((s) => !s.translated_text?.trim());
  const audioReady = editorState?.dependencies.voice_track.state === "current";
  const pending = countIssues(run.issues);
  const left = pendingChecks(t, pending);
  const problems = reportedProblems(pending);
  // Text without a translation is a diagnostic: it stays in the technical details.
  const reason = run.error_detail ? engineText(t, run.error_detail) : null;
  const types = new Set(run.issues.map((i) => String(i.type ?? i.code ?? "")));
  const audioCheck = ["audio_review", "audio_review_required", "audio_review_unavailable"].some((type) => types.has(type));
  return <aside className="flex flex-col gap-2 rounded-md border border-warn-border bg-warn-bg p-3 text-sm text-text-body" role="note"
    aria-label={t("studio.ai.guidance.label")}>
    <strong className="font-semibold text-text-strong">{t(stale.length > 0 ? "studio.ai.guidance.confirmTitle" : "studio.ai.guidance.pausedTitle")}</strong>
    {reason && reason !== run.error_detail && <p className="m-0">{reason}</p>}
    {left.length > 0 && <div>
      <p className="m-0 font-medium text-text-strong">{t("studio.ai.pending.title")}</p>
      <ul className="m-0 list-disc pl-5">{left.map((item) => <li key={item} className="first-letter:uppercase">{item}</li>)}</ul>
    </div>}
    {problems > 0 && <p className="m-0">{t.plural("studio.ai.pending.reported", problems)}</p>}
    {stale.length > 0 ? <p className="m-0">{t(approved ? "studio.ai.guidance.staleApproved" : "studio.ai.guidance.stale", { count: stale.length })}</p>
      : missing.length > 0 ? <p className="m-0">{t("studio.ai.guidance.missing", { count: missing.length })}</p>
        : approved ? <p className="m-0">{t("studio.ai.guidance.approved")}</p>
          : <p className="m-0">{t("studio.ai.guidance.saved")}</p>}
    {audioReady ? <p className="m-0">{t("studio.ai.guidance.audioReady")}</p>
      : editorState && <p className="m-0">{t("studio.ai.guidance.noAudio")}</p>}
    {audioCheck && <p className="m-0">{t("studio.ai.guidance.audioCheck")}</p>}
    <p className="m-0 text-muted">{t("studio.ai.guidance.help")}</p>
    <div className="flex flex-wrap gap-2">
      {onReviewSubtitles && <Button type="button" variant="outline" size="sm" onClick={onReviewSubtitles}>{t("studio.ai.guidance.openSubtitles")}</Button>}
      {onListenAudio && audioReady && <Button type="button" variant="outline" size="sm" onClick={onListenAudio}>{t("studio.ai.guidance.listen")}</Button>}
    </div>
  </aside>;
}
