import { useEffect, useMemo } from "react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { upsertMask, upsertWatermark, type DraftSegment, type EditorDraft } from "@/features/editor/model";
import { VideoCanvas } from "@/features/editor/preview/VideoCanvas";
import { useDraftAss } from "@/features/editor/preview/useDraftAss";
import { SAMPLE_LINE } from "@/features/sources/video-setup-model";
import { hasPlayablePreview, specOf } from "./save-model";
import { selectLayer } from "./setup-boxes";
import { StageRegionEditor } from "./StageRegionEditor";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { useStudioSpec } from "./use-studio-spec";

/** Targets whose own Escape must not also end draw mode: overlays, lists, and fields where a key is typed. */
const OWN_ESCAPE = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], '
  + "input, textarea, select, [contenteditable]:not([contenteditable='false'])";

/** One cue over the whole video, so the engine lays out the sample exactly like a real subtitle. */
const sampleSegment = (draft: EditorDraft): DraftSegment => ({
  id: "draft:sample", start_ms: 0, end_ms: draft.base.duration_ms ?? 3_600_000, source_text: SAMPLE_LINE, translated_text: SAMPLE_LINE,
  voice_enabled: false, translation_status: "complete", review_status: "approved", committed: null,
  region_id: null,
});

/**
 * The studio's stage: the playable preview (VideoCanvas) once there is one, else the frame picker with the box editor.
 * Draw mode (`ui.draw`) shows the box editor over a playable preview too; the video then stays mounted, only hidden,
 * so playback state and the player handle survive.
 */
export function Stage() {
  const t = useT();
  const { api, projectId, sourceId, studio, editor, player } = useStudioContext();
  const draw = useStudio((s) => s.ui.draw);
  const stageMode = useStudio((s) => s.ui.stageMode);
  // Like the panel fieldset: no edits while the AI holds the video, a save runs or a run action starts.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  const blocked = studioBlocked || editorSaving;
  const preview = useEditorState((e) => e.derivedResources?.preview ?? null);
  const editorDraft = useEditorState((e) => e.history?.present ?? null);
  const selectedOverlayId = useEditorState((e) => e.selection.overlayId);
  const spec = useStudioSpec();
  // The canvas shows the spec being edited, whichever side holds it (a dirty setup draft keeps it until saved).
  const draft = useMemo(() => (editorDraft ? { ...editorDraft, render_spec: spec } : null), [editorDraft, spec]);
  const playable = hasPlayablePreview(preview) && !!draft;
  const sample = useStudio((s) => s.ui.sample);
  const shown = useMemo(() => (draft && sample ? { ...draft, segments: [sampleSegment(draft)] } : draft), [draft, sample]);
  const ass = useDraftAss(api, projectId, sourceId, playable ? shown : null, {
    ass: preview?.subtitle_ass ?? null,
    geometry: preview?.geometry ?? null,
  });

  useEffect(() => {
    if (draw === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (e.target instanceof Element && e.target.closest(OWN_ESCAPE)) return;
      studio.getState().setUi({ draw: null });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [draw, studio]);

  // Draw mode only hides the video (it stays mounted), and a hidden video would play on out of sight.
  useEffect(() => {
    if (draw !== null) player.current?.pause();
  }, [draw, player]);

  const showCanvas = playable && draw === null;
  const flipMode = () => studio.getState().setUi({ stageMode: stageMode === "output" ? "source" : "output" });
  return (
    <section aria-label={t("studio.stage.label")} className="flex min-h-72 flex-1 flex-col gap-2 overflow-hidden bg-surface-2 p-3">
      {draw !== null && <div className="flex shrink-0 items-center justify-end gap-2">
        <Button type="button" size="sm" onClick={() => studio.getState().setUi({ draw: null })}>
          <Icons.confirm aria-hidden="true" />{t("studio.stage.doneDrawing")}
        </Button>
      </div>}
      {playable && draft && preview && (
        // No display utility here: it would override the `hidden` attribute.
        <div hidden={draw !== null} className="min-h-0 flex-1">
          <VideoCanvas
            fillAvailableHeight
            ref={player}
            projectId={projectId}
            manifest={preview}
            draft={draft}
            ass={ass.ass}
            geometry={ass.geometry ?? preview.geometry}
            mode={stageMode}
            renderedArtifactId={null}
            selectedOverlayId={selectedOverlayId}
            onSelectOverlay={(overlayId) => selectLayer({ studio, editor }, overlayId)}
            onMaskChange={(m, key) => { if (!blocked) studio.getState().editSpec(specOf((d) => upsertMask(d, m)), key); }}
            onWatermarkChange={(w, key) => { if (!blocked) studio.getState().editSpec(specOf((d) => upsertWatermark(d, w)), key); }}
            onTime={(ms) => studio.getState().setUi({ currentMs: ms })}
            barExtra={<Button type="button" variant="outline" size="sm" title={t("studio.stage.compareHint")} onClick={flipMode}>
              <Icons.compare aria-hidden="true" />{t(stageMode === "output" ? "studio.stage.showSource" : "studio.stage.showEdited")}
            </Button>}
          />
        </div>
      )}
      {!showCanvas && <div className="min-h-0 flex-1"><StageRegionEditor target={draw ?? "boxes"} /></div>}
    </section>
  );
}
