import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/app/IconButton";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { SubtitleTimeline } from "@/features/editor/SubtitleTimeline";
import { cn } from "@/lib/utils";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { writeTimelineSide } from "./timeline-side";

/** The subtitle list, beside or under the stage (`ui.timelineSide`; under it in a narrow window), shown while `ui.timelineVisible`. It follows and seeks the player. */
export function Timeline() {
  const t = useT();
  const { studio, editor, player, setPanel } = useStudioContext();
  const visible = useStudio((s) => s.ui.timelineVisible);
  const right = useStudio((s) => s.ui.timelineSide === "right");
  const follow = useStudio((s) => s.ui.follow);
  const currentMs = useStudio((s) => s.ui.currentMs);
  // Like the panel: no edits while the AI holds the video, or a save or run action is in progress.
  const studioBlocked = useStudio((s) => s.detail?.workflow_status === "ai_running" || s.saving || s.busy);
  const editorSaving = useEditorState((e) => e.saving);
  const empty = useEditorState((e) => !e.history?.present.segments.length);
  if (!visible) return null;
  const flip = () => {
    const side = right ? "bottom" : "right";
    writeTimelineSide(side);
    studio.getState().setUi({ timelineSide: side });
  };
  return (
    // In a short window the rows give way first (down to about one), so the stage keeps its whole frame.
    <section aria-label={t("studio.timeline.title")} data-side={right ? "right" : "bottom"}
      className={cn("flex min-h-40 flex-col overflow-y-auto border-t border-border bg-surface", right && "xl:min-h-0 xl:w-80 xl:shrink-0 xl:border-t-0 xl:border-l")}>
      <div className="flex shrink-0 items-center gap-1 border-b border-border py-1 pr-1.5 pl-3">
        <h2 className="mr-auto text-sm font-medium text-text-strong">{t("studio.timeline.title")}</h2>
        {/* A narrow window always keeps the list under the video, so there is nothing to choose there. */}
        <span className="hidden xl:inline-flex">
          <IconButton icon={right ? Icons.dockBottom : Icons.dockRight} size="sm" label={right ? "studio.timeline.moveBottom" : "studio.timeline.moveRight"} onClick={flip} />
        </span>
        <IconButton icon={Icons.close} size="sm" label="studio.menu.hideTimeline" onClick={() => studio.getState().setUi({ timelineVisible: false })} />
      </div>
      {empty
        ? <EmptyState icon={Icons.subtitles} title={t("studio.timeline.empty")} description={t("studio.timeline.emptyHint")}
            action={<Button type="button" variant="outline" size="sm" onClick={() => setPanel("subtitles")}>{t("studio.timeline.openSubtitles")}</Button>} />
        : <fieldset disabled={studioBlocked || editorSaving} className="m-0 flex min-h-0 min-w-0 flex-1 flex-col border-0 p-0">
            <SubtitleTimeline store={editor} currentMs={currentMs} follow={follow} fill={right} onSeek={(ms) => player.current?.seek(ms)} />
          </fieldset>}
    </section>
  );
}
