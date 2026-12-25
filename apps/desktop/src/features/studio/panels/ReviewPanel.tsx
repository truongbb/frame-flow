import { useT, type MessageKey } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { ApprovalState } from "@/features/ai/ApprovalState";
import { draftBlock } from "../start-gate";
import { formatTimecode } from "@/features/editor/SubtitleTimeline";
import { useJob } from "@/features/jobs/sync-context";
import { VideoAction } from "../PrimaryActionButton";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useReviewState } from "../use-review-state";
import { useStudioSelector } from "../use-studio-spec";
import { useVideoBlocked } from "../use-video-blocked";
import { VoiceJob } from "./AudioPanel";

/** `draftBlock`'s reasons, worded for this screen. Rendering or asking the AI now would leave the user's edits out. */
const BLOCK_REASONS: Partial<Record<MessageKey, MessageKey>> = {
  "studio.ai.blockedSaving": "studio.ai.blockedSaving",
  "studio.ai.blockedConflict": "studio.primary.blockers.conflict",
  "studio.ai.blockedUnsaved": "studio.approval.unsaved",
};

const NO_LINES: string[] = [];

/** Makes the voice again, and says here why it could not: the stage, which shows it otherwise, is hidden on this screen. */
function VoiceAgain() {
  const video = useStudio((s) => s.video);
  const job = useJob(video.voiceJobId);
  const { editor, studio, player, setPanel } = useStudioContext();
  const t = useT();
  // Lines whose voice was made but does not fit their time: making it again changes nothing until the line does.
  const tooLong = useEditorState((e) => {
    const deps = e.derivedResources?.preview.dependencies;
    return deps && !deps.voice_missing.length ? deps.voice_failed : NO_LINES;
  });
  const openLine = () => {
    const line = editor.getState().history?.present.segments.find((s) => tooLong.includes(s.id));
    if (!line) return;
    studio.getState().setUi({ timelineVisible: true });
    editor.getState().select({ segmentId: line.id });
    player.current?.seek(line.start_ms);
    setPanel("subtitles");
  };
  const times = useEditorState((e) => (e.history?.present.segments ?? []).filter((s) => tooLong.includes(s.id)).map((s) => formatTimecode(s.start_ms)).join(", "));
  return <div className="flex flex-col items-start gap-2">
    <p role="status" className="m-0 text-sm text-warn">{tooLong.length ? t.plural("studio.approval.voiceTooLong", tooLong.length, { times }) : t("studio.approval.voiceOld")}</p>
    {tooLong.length > 0 && <Button type="button" variant="outline" size="sm" onClick={openLine}>
      <Icons.subtitles aria-hidden="true" />{t.plural("studio.approval.openLines", tooLong.length)}
    </Button>}
    <VideoAction kind="generateVoice" />
    {video.error ? <p role="alert" className="m-0 text-sm text-danger wrap-anywhere">{video.error}</p> : !tooLong.length && <VoiceJob job={job} running={false} />}
  </div>;
}

/** The "Review video" screen: watch the AI's preview, then render the final video or ask for changes. */
export function ReviewPanel({ note, onNoteChange }: { note: string; onNoteChange(note: string): void }) {
  const t = useT();
  const { api, projectId, sourceId, studio, setPanel } = useStudioContext();
  const state = useReviewState();
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const block = useStudioSelector(draftBlock);
  const working = useVideoBlocked() && !block;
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
      voiceAction={voiceOld ? <VoiceAgain /> : null} working={working}
      onRunStarted={() => { setPanel("ai"); void studio.getState().reloadDetail(); }} />
  </fieldset>;
}
