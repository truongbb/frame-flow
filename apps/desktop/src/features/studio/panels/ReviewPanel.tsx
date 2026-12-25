import { useT, type MessageKey } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { ApprovalState } from "@/features/ai/ApprovalState";
import { draftBlock } from "../start-gate";
import { VideoAction } from "../PrimaryActionButton";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useReviewState } from "../use-review-state";
import { useStudioSelector } from "../use-studio-spec";

/** `draftBlock`'s reasons, worded for this screen. Rendering or asking the AI now would leave the user's edits out. */
const BLOCK_REASONS: Partial<Record<MessageKey, MessageKey>> = {
  "studio.ai.blockedSaving": "studio.ai.blockedSaving",
  "studio.ai.blockedConflict": "studio.primary.blockers.conflict",
  "studio.ai.blockedUnsaved": "studio.approval.unsaved",
};

/** The "Review video" screen: watch the AI's preview, then render the final video or ask for changes. */
export function ReviewPanel({ note, onNoteChange }: { note: string; onNoteChange(note: string): void }) {
  const t = useT();
  const { api, projectId, sourceId, studio, setPanel } = useStudioContext();
  const state = useReviewState();
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const block = useStudioSelector(draftBlock);
  const revision = useStudio((s) => s.detail?.source.editor_revision ?? null);
  // The final video is refused while a voiced line has no voice of its current text.
  const voiceOld = useEditorState((e) => {
    const track = e.derivedResources?.preview.dependencies.voice_track;
    return !!track && track.state !== "current" && !!e.history?.present.segments.some((s) => s.voice_enabled);
  });
  if (state === "none") return (
    <Section icon={Icons.approve} title={t("studio.rail.review")}>
      <p className="m-0 text-sm text-muted">{t("studio.approval.nothingYet")}</p>
      <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => setPanel("ai")}>{t("studio.approval.openAI")}</Button>
    </Section>
  );
  return <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
    {/* A new run takes the video back: follow it in the AI panel. */}
    <ApprovalState api={api} projectId={projectId} sourceId={sourceId} note={note} onNoteChange={onNoteChange}
      revision={revision} blockReason={block && BLOCK_REASONS[block]}
      voiceAction={voiceOld ? <VideoAction kind="generateVoice" /> : null}
      onRunStarted={() => { setPanel("ai"); void studio.getState().reloadDetail(); }} />
  </fieldset>;
}
