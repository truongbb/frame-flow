import type { ApiLike } from "@/lib/api/api-like";
import { stripSpecUi } from "@/features/editor/model";
import type { ApplyLibraryStyleResponse, MaterializePresetResponse, PresetFromSourceResponse, PresetValue, Watermark } from "@/lib/api/types";

const enc = encodeURIComponent;

/** The preset's watermarks (slot order, new ids) and style, copied into the video's project. Writes no spec. */
export function materializePreset(api: ApiLike, projectId: string, sourceId: string, presetId: string, expectedRevision?: number): Promise<MaterializePresetResponse> {
  return api.post<MaterializePresetResponse>(`/sources/${enc(sourceId)}/materialize-preset`, { preset_id: presetId, ...(expectedRevision === undefined ? {} : { expected_revision: expectedRevision }) }, { projectId });
}

/** A new draft watermark (new id) whose files were copied from the library into the project. */
export function addLibraryWatermark(api: ApiLike, projectId: string, sourceId: string, libraryId: string): Promise<Watermark> {
  return api.post<Watermark>(`/sources/${enc(sourceId)}/library/watermarks`, { library_id: libraryId }, { projectId });
}

/** The library style to merge into the draft, and the fields it sets. Writes no spec. */
export function applyLibraryStyle(api: ApiLike, projectId: string, sourceId: string, libraryId: string, overwriteAll: boolean): Promise<ApplyLibraryStyleResponse> {
  return api.post<ApplyLibraryStyleResponse>(`/sources/${enc(sourceId)}/library/subtitle-style`, { library_id: libraryId, overwrite_all: overwriteAll }, { projectId });
}

/** Create a preset from a video draft; its files become library items, listed in `created_library_items`. */
export function presetFromSource(api: ApiLike, projectId: string, input: { sourceId: string; preset: PresetValue; name: string }): Promise<PresetFromSourceResponse> {
  // The UI-only library id of a draft watermark is not the engine's to see.
  const defaults = input.preset.render_spec_defaults;
  const preset: PresetValue = { ...input.preset, ...(defaults ? { render_spec_defaults: stripSpecUi(defaults) } : {}) };
  return api.post<PresetFromSourceResponse>("/presets/from-source", { source_id: input.sourceId, preset, name: input.name.trim() }, { projectId });
}
