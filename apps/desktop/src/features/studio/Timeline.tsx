import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { SubtitleTimeline } from "@/features/editor/SubtitleTimeline";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";

/** The docked subtitle timeline under the stage, shown while `ui.timelineVisible`; it follows and seeks the player. */
export function Timeline() {
  const t = useT();
  const { editor, player, setPanel } = useStudioContext();
  const visible = useStudio((s) => s.ui.timelineVisible);
  const follow = useStudio((s) => s.ui.follow);
  const currentMs = useStudio((s) => s.ui.currentMs);
  // Like the panel: no edits while the AI holds the video, or a save or run action is in progress.
  const studioBlocked = useStudio((s) => s.detail?.workflow_status === "ai_running" || s.saving || s.busy);
  const editorSaving = useEditorState((e) => e.saving);
  const empty = useEditorState((e) => !e.history?.present.segments.length);
  if (!visible) return null;
  return (
    // In a short window the rows give way first (down to about one), so the stage keeps its whole frame.
    <div className="flex min-h-40 flex-col overflow-y-auto border-t border-border bg-surface">
      {empty
        ? <EmptyState icon={Icons.subtitles} title={t("studio.timeline.empty")} description={t("studio.timeline.emptyHint")}
            action={<Button type="button" variant="outline" size="sm" onClick={() => setPanel("subtitles")}>{t("studio.timeline.openSubtitles")}</Button>} />
        : <fieldset disabled={studioBlocked || editorSaving} className="m-0 flex min-h-0 min-w-0 flex-col border-0 p-0">
            <SubtitleTimeline store={editor} currentMs={currentMs} follow={follow} onSeek={(ms) => player.current?.seek(ms)} />
          </fieldset>}
    </div>
  );
}
