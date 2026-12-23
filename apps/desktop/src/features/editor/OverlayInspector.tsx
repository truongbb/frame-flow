import { useStore } from "zustand";
import type { StoreApi } from "zustand/vanilla";
import { useT } from "@/i18n";
import type { ApiLike } from "@/lib/api/api-like";
import type { Mask, Watermark } from "@/lib/api/types";
import type { EditorStoreState } from "./store";
import {
  applySubtitleRegion,
  removeMask,
  removeWatermark,
  updateTransform,
  upsertMask,
  upsertWatermark,
  type EditorDraft,
} from "./model";
import type { StageMode } from "./preview/geometry";
import {
  AddMaskButton, AddWatermarkButtons, MaskFields, OverlaySelect, RecalculateRegion, TransformFields, WatermarkFields,
} from "./OverlayFields";

/** The editor page's overlay inspector: the shared OverlayFields over the editor store. Removed with EditorPage. */
export function OverlayInspector({
  store,
  api,
  projectId,
  sourceId,
  disabled = false,
  onModeChange,
}: {
  store: StoreApi<EditorStoreState>;
  api: ApiLike;
  projectId: string;
  sourceId?: string;
  /** The page's lock (the AI holds the video). Its fieldset disables the form controls, but not the sliders. */
  disabled?: boolean;
  onModeChange(mode: StageMode): void;
}) {
  const t = useT();
  const draft = useStore(store, (s) => s.history?.present);
  const selected = useStore(store, (s) => s.selection.overlayId);
  if (!draft) return null;
  const apply = (fn: (d: EditorDraft) => EditorDraft, key?: string) => store.getState().apply(fn, key);
  const spec = draft.render_spec;
  const mask = spec.masks.find((m) => m.id === selected);
  const watermark = spec.watermarks.find((w) => w.id === selected);
  const add = (fn: (d: EditorDraft) => EditorDraft, id: string) => {
    apply(fn);
    store.getState().select({ overlayId: id });
  };
  return (
    <section aria-label={t("studio.regions.masks")} className="editor-inspector flex flex-col gap-3">
      {sourceId && <RecalculateRegion api={api} projectId={projectId} sourceId={sourceId}
        onDetected={(box, keyframes) => apply((d) => applySubtitleRegion(d, box, keyframes))} />}
      <div className="flex flex-wrap gap-2">
        <AddMaskButton onAdd={(m: Mask) => add((d) => upsertMask(d, m), m.id)} />
        <AddWatermarkButtons api={api} projectId={projectId} onAdd={(w: Watermark) => add((d) => upsertWatermark(d, w), w.id)} />
      </div>
      <OverlaySelect masks={spec.masks} watermarks={spec.watermarks} value={selected}
        onChange={(overlayId) => store.getState().select({ overlayId })} />
      {mask && <MaskFields key={mask.id} mask={mask} isSubtitleCover={mask.id === spec.subtitle_box_mask_id}
        onChange={(patch) => apply((d) => upsertMask(d, { ...mask, ...patch }))} onRemove={() => apply((d) => removeMask(d, mask.id))} />}
      {watermark && <WatermarkFields watermark={watermark} disabled={disabled}
        onChange={(patch) => apply((d) => upsertWatermark(d, { ...watermark, ...patch }))}
        onRemove={() => apply((d) => removeWatermark(d, watermark.id))} />}
      <TransformFields transform={spec.transform} durationMs={draft.base.duration_ms ?? null} disabled={disabled}
        onChange={(patch, key) => {
          apply((d) => updateTransform(d, patch), key);
          // A custom crop is set on the source frame.
          if (patch.crop_preset !== undefined) onModeChange(patch.crop_preset === "custom" ? "source" : "output");
        }} />
    </section>
  );
}
