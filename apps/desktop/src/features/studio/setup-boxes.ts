import type { StoreApi } from "zustand";
import type { EditableRect } from "@/lib/ui/RegionEditor";
import type { DraftRenderSpec } from "@/features/editor/model";
import {
  applyBoxes, boxesFromSpec, DEFAULT_FONT_SIZE_PX, fontSizeForBox, REGION_BOX_PREFIX, SUBTITLE_BOX_ID, type SetupBox,
} from "@/features/sources/video-setup-model";
import type { EditorStoreState } from "@/features/editor/store";
import { getPlacementInputs } from "@/features/editor/preview/watermark-measure";
import { resolveWatermarkRect } from "@/features/editor/preview/watermark-placement";
import type { NormalizedRect, Watermark } from "@/lib/api/types";
import type { StudioState } from "./studio-store";

/** The two stores a box edit touches (a StudioContextValue fits). */
export interface BoxStores { studio: StoreApi<StudioState>; editor: StoreApi<EditorStoreState> }

/** The output frame a placed watermark is resolved in: the target size, or the source's own where none is set. */
export function outputSize(spec: DraftRenderSpec, source: { width?: number | null; height?: number | null } | null | undefined): { width: number; height: number } | null {
  const width = spec.transform.target_width ?? source?.width;
  const height = spec.transform.target_height ?? source?.height;
  return width && height ? { width, height } : null;
}

/** Where a watermark is drawn: its placement resolved, or its own rect when it has none or the frame is unknown. */
export function drawnWatermarkRect(w: Watermark, size: { width: number; height: number } | null): NormalizedRect {
  return size ? resolveWatermarkRect(w, size.width, size.height, getPlacementInputs(w.id)) : w.rect;
}

/** The canvas layer of a box: the same id, except the subtitle box, whose layer is its cover mask. */
function layerOf(spec: DraftRenderSpec, boxId: string | null): string | null {
  if (boxId?.startsWith(REGION_BOX_PREFIX)) return spec.subtitle_regions.find((r) => `${REGION_BOX_PREFIX}${r.id}` === boxId)?.mask_id ?? null;
  return boxId === SUBTITLE_BOX_ID ? spec.subtitle_box_mask_id ?? null : boxId;
}

/**
 * Selects one box everywhere: the stage's `ui.selectedBoxId` (box ids, which the Regions panel reads too) and the
 * canvas's editor `overlayId` (layer ids). Every box selection goes through here or `selectLayer`, so the two never
 * disagree.
 */
export function selectBox({ studio, editor }: BoxStores, boxId: string | null): void {
  studio.getState().setUi({ selectedBoxId: boxId });
  editor.getState().select({ overlayId: layerOf(studio.getState().spec(), boxId) });
}

/** Selects a canvas layer (a mask or watermark id) everywhere; the subtitle cover selects the subtitle box. */
export function selectLayer(stores: BoxStores, layerId: string | null): void {
  const spec = stores.studio.getState().spec();
  const region = spec.subtitle_regions.find((r) => r.mask_id === layerId);
  const cover = spec.subtitle_box_mask_id ?? null;
  selectBox(stores, region ? `${REGION_BOX_PREFIX}${region.id}` : layerId !== null && layerId === cover ? SUBTITLE_BOX_ID : layerId);
}

/**
 * Writes the boxes the stage editor reports back into the spec being edited, through
 * studio.editSpec whichever side owns the spec. A rect with an unknown id is a new box of `ui.boxKind`: a new subtitle
 * box replaces the old one and, as the first box drawn, sizes an untouched font for `frameHeight`; logos and watermarks
 * accumulate. A box whose rect is missing is removed. The new box, if any, becomes the selected one. `key` is the undo
 * coalescing key (StageRegionEditor passes "stage:boxes"); without one the edit is its own undo step.
 */
export function writeBoxes(stores: BoxStores, rects: EditableRect[], frameHeight: number, key?: string): void {
  const st = stores.studio.getState();
  const kind = st.ui.boxKind;
  const known = new Map(boxesFromSpec(st.spec()).map((b) => [b.id, b.kind]));
  const created = rects.filter((r) => !known.has(r.id));
  const drewSubtitle = created.length > 0 && kind === "subtitle";
  const next: SetupBox[] = rects
    // A newly drawn subtitle box replaces the previous one; logos and watermarks accumulate.
    .filter((r) => !(drewSubtitle && known.get(r.id) === "subtitle"))
    .map((r) => {
      const k = known.get(r.id) ?? kind;
      return { ...r, kind: k, id: k === "subtitle" && !r.id.startsWith(REGION_BOX_PREFIX) ? SUBTITLE_BOX_ID : r.id };
    });
  const source = st.detail?.source;
  st.editSpec((s) => {
    // A placed watermark is shown at its resolved rect, so a box that comes back there has not moved: it keeps its
    // placement and stored rect. One that comes back elsewhere was moved or resized by hand and becomes a free rect.
    const size = outputSize(s, source);
    const nextSpec = applyBoxes(s, next, undefined, (w) => drawnWatermarkRect(w, size));
    const firstBox = !s.subtitle_box && nextSpec.subtitle_box;
    // Plan B §4.1: an untouched size follows the first box drawn (two lines fit in the box).
    if (!firstBox || nextSpec.subtitle_style.font_size_px !== DEFAULT_FONT_SIZE_PX) return nextSpec;
    return { ...nextSpec, subtitle_style: { ...nextSpec.subtitle_style, font_size_px: fontSizeForBox(firstBox.height * frameHeight) } };
  }, key);
  const made = created[0];
  if (made) selectBox(stores, kind === "subtitle" ? SUBTITLE_BOX_ID : made.id);
}

/** Removes one box (`SetupBox.id`) as its own undo step, never merged with another edit, and drops it from the
 *  selection. Delete on the stage removes a box through `writeBoxes` as well, keyed like the stage's other edits. */
export function removeBox(stores: BoxStores, id: string): void {
  const rest = boxesFromSpec(stores.studio.getState().spec()).filter((b) => b.id !== id);
  // No rect is new, so no font is sized and the frame height is not read.
  writeBoxes(stores, rest, 0);
  if (stores.studio.getState().ui.selectedBoxId === id) selectBox(stores, null);
}
