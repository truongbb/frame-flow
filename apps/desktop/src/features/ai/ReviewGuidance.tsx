import type { EditorState } from "@/lib/api/types";
import type { AIRun } from "./ai-api";

export function ReviewGuidance({ run, editorState, onReviewSubtitles, onListenAudio }: {
  run: AIRun;
  editorState?: EditorState;
  onReviewSubtitles?(): void;
  onListenAudio?(): void;
}) {
  if (run.state !== "waiting_review" || ["request_unknown", "tool_unknown"].includes(run.step)) return null;
  const segments = editorState?.segments ?? [];
  const stale = segments.filter((s) => ["stale", "context_stale"].includes(s.translation_status));
  const approved = segments.length > 0 && segments.every((s) => s.review_status === "approved");
  const missing = segments.filter((s) => !s.translated_text?.trim());
  const audioReady = editorState?.dependencies.voice_track.state === "current";
  const types = new Set(run.issues.map((i) => String(i.type ?? i.code ?? "")));
  const audioCheck = ["audio_review", "audio_review_required", "audio_review_unavailable"].some((t) => types.has(t));
  return <aside className="ai-review-guidance" role="note" aria-label="Review required">
    <strong>{stale.length > 0 ? "Confirm the translations you want to keep" : "AI has paused"}</strong>
    {stale.length > 0 ? <p>{approved ? "Your subtitles are approved, but " : ""}{stale.length} translations need confirmation for the current source or settings. Open Subtitles, choose Confirm translations, then save your changes.</p>
      : missing.length > 0 ? <p>{missing.length} subtitles still need a translation. Open Subtitles to complete them.</p>
        : approved ? <p>Your subtitles are approved. You do not need to approve them again.</p>
          : <p>AI saved its progress before pausing. Review any changes you want to keep.</p>}
    {audioReady ? <p>Voice audio is ready. Listen to the full track in Audio, or select a subtitle to hear its spoken line.</p>
      : editorState && <p>No current voice track is available yet. Resume the run so AI can continue preparing it.</p>}
    {audioCheck && <p>AI still needs to finish checking the generated audio. Choose Resume run to continue those checks.</p>}
    <p className="field-help">Resume run rechecks your saved results and continues the remaining work. Subtitle approval only confirms the text; it does not approve audio.</p>
    <div className="section-actions">
      {onReviewSubtitles && <button type="button" className="button secondary small" onClick={onReviewSubtitles}>Open Subtitles</button>}
      {onListenAudio && audioReady && <button type="button" className="button secondary small" onClick={onListenAudio}>Listen to voice</button>}
    </div>
  </aside>;
}
