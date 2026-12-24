import { useCallback } from "react";
import { useT, type MessageKey } from "@/i18n";
import { useResource } from "@/lib/use-resource";
import { getWorkflowSettings } from "@/features/settings/api";
import { AIRunPanel } from "@/features/ai/AIRunPanel";
import { WorkflowConnection } from "@/features/ai/WorkflowConnection";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { WorkflowModePicker } from "@/features/sources/WorkflowModePicker";
import type { EditorStoreState } from "@/features/editor/store";
import { selectCanSave, selectConflict, selectDirty, type StudioState } from "../studio-store";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector } from "../use-studio-spec";

/** Why the AI run cannot start or resume over the editor draft; null when it can. */
function draftBlock(s: StudioState, e: EditorStoreState): MessageKey | null {
  if (s.saving || e.saving) return "studio.ai.blockedSaving";
  if (selectConflict(s, e) || e.serverAhead) return "studio.ai.blockedConflict";
  if (selectDirty(s, e)) return "studio.ai.blockedUnsaved";
  return null;
}

/** The AI panel: the way to Review video once the AI is done, then one block with the mode, the note, the AI connection and the AI run. */
export function AIPanel() {
  const t = useT();
  const { api, projectId, sourceId, studio, editor, setPanel } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const noteEdit = useStudio((s) => s.noteEdit);
  // Run actions (mode, note, Start) are dropped while a save, a run action or a video action is in progress.
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const block = useStudioSelector(draftBlock);
  const canSave = useStudioSelector(selectCanSave);
  const editorRevision = useEditorState((e) => e.history?.present.expected_editor_revision ?? 0);
  const editorState = useEditorState((e) => e.derivedResources?.editor);
  const workflowDefaults = useResource(() => getWorkflowSettings(api).catch(() => null), [api]);
  const refreshEditor = useCallback(() => editor.getState().refreshResources(), [editor]);
  // Resuming, pausing or cancelling a run starts no job, so nothing else tells the studio to lock or unlock.
  const syncRunState = useCallback((state: string) => {
    const s = studio.getState();
    if (s.status === "ready" && s.detail?.ai_run?.state !== state) void s.reloadDetail();
  }, [studio]);
  if (!detail) return null;

  const mode = detail.effective_workflow_mode;
  const notDownloaded = detail.source.source_status !== "downloaded";
  const actions = studio.getState();
  return <div className="flex flex-col gap-3">
    {mode !== "manual" && detail.workflow_status === "awaiting_approval" &&
      <div role="note" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-ok-border bg-ok-bg p-3 text-sm text-text-body">
        {t("studio.approval.ready")}
        <Button type="button" size="sm" onClick={() => setPanel("review")}><Icons.approve aria-hidden="true" />{t("studio.rail.review")}</Button>
      </div>}
    <WorkflowModePicker mode={detail.workflow_mode} effectiveMode={mode} defaultMode={workflowDefaults.data?.default_mode ?? null}
      note={noteEdit ?? detail.workflow_note ?? ""} busy={busy || notDownloaded}
      onModeChange={(m) => void actions.changeMode(m)} onNoteChange={(n) => actions.setNote(n)}>
      {mode === "manual" ? <p className="m-0 text-sm text-muted">{t("studio.ai.manualExplain")}</p>
        : <WorkflowConnection api={api} />}
      {/* AIRunPanel reads the run list once and then follows only its own runs. A run started elsewhere (Start, Ask AI
          to keep fixing) becomes the video's newest run (ai_run), so keying by it makes the panel pick the run up. */}
      <AIRunPanel key={detail.ai_run?.id ?? "none"} api={api} projectId={projectId} sourceId={sourceId} editorRevision={editorRevision} editorState={editorState}
        onSourceChange={refreshEditor} onRunState={syncRunState} draftBlocked={block !== null} draftBlockReason={block ? t(block) : undefined}
        onSaveDraft={canSave ? () => void actions.saveAll() : undefined}
        onReviewDraft={() => setPanel("subtitles")} onListenAudio={() => setPanel("audio")} />
    </WorkflowModePicker>
  </div>;
}
