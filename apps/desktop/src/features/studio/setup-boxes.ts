import type { StoreApi } from "zustand";
import type { EditableRect } from "@/lib/ui/RegionEditor";
import {
  applyBoxes, boxesFromSpec, DEFAULT_FONT_SIZE_PX, fontSizeForBox, SUBTITLE_BOX_ID, type SetupBox,
} from "@/features/sources/video-setup-model";
import type { EditorStoreState } from "@/features/editor/store";
import type { StudioState } from "./studio-store";

/**
 * Writes the boxes the stage editor reports back into the spec being edited (VideoSetupPage.tsx:141-163), through
 * studio.editSpec whichever side owns the spec. A rect with an unknown id is a new box of `ui.boxKind`: a new subtitle
 * box replaces the old one and, as the first box drawn, sizes an untouched font for `frameHeight`; logos and watermarks
 * accumulate. A box whose rect is missing is removed. The new box, if any, becomes the selected one.
 */
export function writeBoxes(studio: StoreApi<StudioState>, rects: EditableRect[], frameHeight: number): void {
  const st = studio.getState();
  const kind = st.ui.boxKind;
  const known = new Map(boxesFromSpec(st.spec()).map((b) => [b.id, b.kind]));
  const created = rects.filter((r) => !known.has(r.id));
  const drewSubtitle = created.length > 0 && kind === "subtitle";
  const next: SetupBox[] = rects
    // A newly drawn subtitle box replaces the previous one; logos and watermarks accumulate.
    .filter((r) => !(drewSubtitle && known.get(r.id) === "subtitle"))
    .map((r) => {
      const k = known.get(r.id) ?? kind;
      return { ...r, kind: k, id: k === "subtitle" ? SUBTITLE_BOX_ID : r.id };
    });
  st.editSpec((s) => {
    const nextSpec = applyBoxes(s, next);
    const firstBox = !s.subtitle_box && nextSpec.subtitle_box;
    // Plan B §4.1: an untouched size follows the first box drawn (two lines fit in the box).
    if (!firstBox || nextSpec.subtitle_style.font_size_px !== DEFAULT_FONT_SIZE_PX) return nextSpec;
    return { ...nextSpec, subtitle_style: { ...nextSpec.subtitle_style, font_size_px: fontSizeForBox(firstBox.height * frameHeight) } };
  }, "gesture:boxes");
  const made = created[0];
  if (made) studio.getState().setUi({ selectedBoxId: kind === "subtitle" ? SUBTITLE_BOX_ID : made.id });
}

/** Removes one box (`SetupBox.id`) the way Delete on the stage does, and drops it from both selections: the stage's
 *  `ui.selectedBoxId` and the canvas's editor `overlayId` (the subtitle box's layer is its cover mask). */
export function removeBox(studio: StoreApi<StudioState>, editor: StoreApi<EditorStoreState>, id: string): void {
  const spec = studio.getState().spec();
  const layer = id === SUBTITLE_BOX_ID ? spec.subtitle_box_mask_id ?? null : id;
  const rest = boxesFromSpec(spec).filter((b) => b.id !== id);
  // No rect is new, so no font is sized and the frame height is not read.
  writeBoxes(studio, rest, 0);
  if (studio.getState().ui.selectedBoxId === id) studio.getState().setUi({ selectedBoxId: null });
  if (layer !== null && editor.getState().selection.overlayId === layer) editor.getState().select({ overlayId: null });
}
