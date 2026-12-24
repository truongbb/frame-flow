import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { ApprovalState } from "@/features/ai/ApprovalState";
import { useStudioContext } from "../StudioContext";
import { useReviewState } from "../use-review-state";
import { useStudioSelector } from "../use-studio-spec";

/** The "Review video" screen: watch the AI's preview, then render the final video or ask for changes. */
export function ReviewPanel({ note, onNoteChange }: { note: string; onNoteChange(note: string): void }) {
  const t = useT();
  const { api, projectId, sourceId, studio, setPanel } = useStudioContext();
  const state = useReviewState();
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  if (state === "none") return (
    <Section icon={Icons.approve} title={t("studio.rail.review")}>
      <p className="m-0 text-sm text-muted">{t("studio.approval.nothingYet")}</p>
      <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => setPanel("ai")}>{t("studio.approval.openAI")}</Button>
    </Section>
  );
  return <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
    {/* A new run takes the video back: follow it in the AI panel. */}
    <ApprovalState api={api} projectId={projectId} sourceId={sourceId} note={note} onNoteChange={onNoteChange}
      onRunStarted={() => { setPanel("ai"); void studio.getState().reloadDetail(); }} />
  </fieldset>;
}
