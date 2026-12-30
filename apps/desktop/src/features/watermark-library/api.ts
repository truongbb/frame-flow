import type { ApiLike } from "@/lib/api/api-like";
import type { Watermark, WatermarkLibraryCreate, WatermarkLibraryItem, WatermarkLibraryUpdate } from "@/lib/api/types";

const enc = encodeURIComponent;

export type { WatermarkLibraryItem };

export interface WatermarkFiles { image?: File | null; font?: File | null }

function form(data: WatermarkLibraryCreate | WatermarkLibraryUpdate, files: WatermarkFiles): FormData {
  const body = new FormData();
  body.append("data", JSON.stringify(data));
  if (files.image) body.append("image", files.image);
  if (files.font) body.append("font", files.font);
  return body;
}

// The library is app-wide: no project header.
export function listWatermarkItems(api: ApiLike): Promise<WatermarkLibraryItem[]> { return api.get<WatermarkLibraryItem[]>("/watermark-library"); }

export function getWatermarkItem(api: ApiLike, id: string): Promise<WatermarkLibraryItem> { return api.get<WatermarkLibraryItem>(`/watermark-library/${enc(id)}`); }

export function createWatermarkItem(api: ApiLike, data: WatermarkLibraryCreate, files: WatermarkFiles = {}): Promise<WatermarkLibraryItem> {
  return api.postForm<WatermarkLibraryItem>("/watermark-library", form(data, files));
}

/** `data.expected_revision` must be the revision the user edited; a stale one gives REVISION_CONFLICT. */
export function updateWatermarkItem(api: ApiLike, id: string, data: WatermarkLibraryUpdate, files: WatermarkFiles = {}): Promise<WatermarkLibraryItem> {
  return api.putForm<WatermarkLibraryItem>(`/watermark-library/${enc(id)}`, form(data, files));
}

/** 409 LIBRARY_ITEM_IN_USE (`details.presets`) while a preset uses the item. */
export function deleteWatermarkItem(api: ApiLike, id: string): Promise<void> { return api.delete<void>(`/watermark-library/${enc(id)}`); }

/** Path of the item's image or font; the route needs the API token, so fetch it with `fetchWatermarkContent`. */
export function watermarkContentPath(id: string, part: "image" | "font"): string { return `/watermark-library/${enc(id)}/content?part=${part}`; }

export function fetchWatermarkContent(api: ApiLike, id: string, part: "image" | "font"): Promise<Blob> { return api.getBlob(watermarkContentPath(id, part)); }

/** Save a draft watermark of a video into the library; a same-content item is returned instead of a copy. */
export function watermarkFromSource(api: ApiLike, projectId: string, input: { sourceId: string; watermark: Watermark; name: string }): Promise<WatermarkLibraryItem> {
  return api.post<WatermarkLibraryItem>("/watermark-library/from-source", { source_id: input.sourceId, watermark: input.watermark, name: input.name.trim() }, { projectId });
}
