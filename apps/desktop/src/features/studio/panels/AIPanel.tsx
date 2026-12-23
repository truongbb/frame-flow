import { useCallback, useMemo } from "react";
import { useT, type MessageKey } from "@/i18n";
import { useResource } from "@/lib/use-resource";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { getWorkflowSettings } from "@/features/settings/api";
import { AIRunPanel } from "@/features/ai/AIRunPanel";
import { ApprovalState } from "@/features/ai/ApprovalState";
import { WorkflowModePicker } from "@/features/sources/WorkflowModePicker";
import { AIChosenSettings } from "@/features/sources/AIChosenSettings";
import { CLONE_PROVIDERS, setupErrors, type SetupDraft } from "@/features/sources/video-setup-model";
import type { EditorStoreState } from "@/features/editor/store";
import { selectCanSave, selectConflict, selectDirty, type StudioState } from "../studio-store";
import { startBlockers } from "../primary-action";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector, useStudioSpec } from "../use-studio-spec";

/** Start (AI modes) is off for the same reasons as on Video Setup (VideoSetupPage.tsx:557-561, 626). */
function startDisabled(s: StudioState, e: EditorStoreState): boolean {
  const d = s.detail;
  if (!d) return true;
  const aiAuto = d.effective_workflow_mode === "ai_auto";
  const voice = s.localization()?.voice;
  const cloneVoice = !voice || CLONE_PROVIDERS.includes(voice.provider);
  const extractionMode = s.extraction.form?.mode ?? s.setup.draft?.extraction_mode;
  const setupErrorCount = extractionMode ? setupErrors({ render_spec: s.spec(), localization_settings: null, extraction_mode: extractionMode }).length : 0;
  const blockers = startBlockers({
    setupStatus: d.setup_status, workflowMode: d.effective_workflow_mode, aiRunning: d.workflow_status === "ai_running",
    referenceMissing: cloneVoice && !voice?.reference_artifact_id, referencePending: s.reference.file !== null, setupErrorCount,
  });
  return blockers.length > 0 || selectConflict(s, e) || (!aiAuto && selectDirty(s, e));
}

/** Why the AI run cannot start or resume over the editor draft (EditorPage.tsx:400-405); null when it can. */
function draftBlock(s: StudioState, e: EditorStoreState): MessageKey | null {
  if (s.saving || e.saving) return "studio.ai.blockedSaving";
  if (selectConflict(s, e) || e.serverAhead) return "studio.ai.blockedConflict";
  if (selectDirty(s, e)) return "studio.ai.blockedUnsaved";
  return null;
}

/** The AI panel: approval state, workflow mode and note with Start, what the AI chose, and the AI run. */
export function AIPanel() {
  const t = useT();
  const { api, projectId, sourceId, studio, editor, setPanel } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const noteEdit = useStudio((s) => s.noteEdit);
  // Run actions (mode, note, Start) are dropped while a save, a run action or a video action is in progress.
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const noStart = useStudioSelector(startDisabled);
  const block = useStudioSelector(draftBlock);
  const canSave = useStudioSelector(selectCanSave);
  const spec = useStudioSpec();
  const localization = useStudioSelector((s) => s.localization());
  const extractionMode = useStudio((s) => s.extraction.form?.mode ?? s.setup.draft?.extraction_mode ?? null);
  const editorRevision = useEditorState((e) => e.history?.present.expected_editor_revision ?? 0);
  const editorState = useEditorState((e) => e.derivedResources?.editor);
  const workflowDefaults = useResource(() => getWorkflowSettings(api).catch(() => null), [api]);
  const refreshEditor = useCallback(() => editor.getState().refreshResources(), [editor]);
  const chosenDraft = useMemo<SetupDraft | null>(
    () => extractionMode ? { render_spec: spec, localization_settings: localization, extraction_mode: extractionMode } : null,
    [spec, localization, extractionMode],
  );
  if (!detail) return null;

  const mode = detail.effective_workflow_mode;
  const notDownloaded = detail.source.source_status !== "downloaded";
  const aiRunning = detail.workflow_status === "ai_running";
  const actions = studio.getState();
  const action = mode === "manual" ? null : <>
    {aiRunning && <p role="status" className="m-0 text-sm text-warn">{t("studio.ai.running")}</p>}
    <Button type="button" disabled={busy || notDownloaded || noStart} onClick={() => void actions.startPipeline("preview_rendered")}>
      <Icons.start aria-hidden="true" />{t("studio.ai.start")}
    </Button>
  </>;
  return <div className="flex flex-col gap-3">
    {mode !== "manual" && detail.workflow_status === "awaiting_approval" &&
      <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
        <ApprovalState api={api} projectId={projectId} sourceId={sourceId} onRunStarted={() => void actions.reloadDetail()} />
      </fieldset>}
    <WorkflowModePicker mode={detail.workflow_mode} effectiveMode={mode} defaultMode={workflowDefaults.data?.default_mode ?? null}
      note={noteEdit ?? detail.workflow_note ?? ""} busy={busy || notDownloaded}
      onModeChange={(m) => void actions.changeMode(m)} onNoteChange={(n) => actions.setNote(n)} action={action} />
    {mode === "manual" && <p className="m-0 text-sm text-muted">{t("studio.ai.manualExplain")}</p>}
    {mode === "ai_auto" && chosenDraft &&
      <AIChosenSettings draft={chosenDraft} detail={detail} busy={busy} onSwitch={() => void actions.changeMode("ai_review")} />}
    {/* AIRunPanel reads the run list once and then follows only its own runs. A run started elsewhere (Start, Ask AI
        to keep fixing) becomes the video's newest run (ai_run), so keying by it makes the panel pick the run up. */}
    <AIRunPanel key={detail.ai_run?.id ?? "none"} api={api} projectId={projectId} sourceId={sourceId} editorRevision={editorRevision} editorState={editorState}
      onSourceChange={refreshEditor} draftBlocked={block !== null} draftBlockReason={block ? t(block) : undefined}
      onSaveDraft={canSave ? () => void actions.saveAll() : undefined}
      onReviewDraft={() => setPanel("subtitles")} onListenAudio={() => setPanel("audio")} />
  </div>;
}
