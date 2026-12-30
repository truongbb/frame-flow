import type { ApiLike } from "@/lib/api/api-like";
import type { SubtitleStyle, SubtitleStyleLibraryCreate, SubtitleStyleLibraryItem, SubtitleStyleLibraryUpdate } from "@/lib/api/types";

const enc = encodeURIComponent;

export type { SubtitleStyleLibraryItem };

function form(data: SubtitleStyleLibraryCreate | SubtitleStyleLibraryUpdate, font?: File | null): FormData {
  const body = new FormData();
  body.append("data", JSON.stringify(data));
  if (font) body.append("font", font);
  return body;
}

// The library is app-wide: no project header.
export function listStyleItems(api: ApiLike): Promise<SubtitleStyleLibraryItem[]> { return api.get<SubtitleStyleLibraryItem[]>("/subtitle-style-library"); }

export function getStyleItem(api: ApiLike, id: string): Promise<SubtitleStyleLibraryItem> { return api.get<SubtitleStyleLibraryItem>(`/subtitle-style-library/${enc(id)}`); }

export function createStyleItem(api: ApiLike, data: SubtitleStyleLibraryCreate, font?: File | null): Promise<SubtitleStyleLibraryItem> {
  return api.postForm<SubtitleStyleLibraryItem>("/subtitle-style-library", form(data, font));
}

/** `data.expected_revision` must be the revision the user edited; a stale one gives REVISION_CONFLICT. */
export function updateStyleItem(api: ApiLike, id: string, data: SubtitleStyleLibraryUpdate, font?: File | null): Promise<SubtitleStyleLibraryItem> {
  return api.putForm<SubtitleStyleLibraryItem>(`/subtitle-style-library/${enc(id)}`, form(data, font));
}

/** 409 LIBRARY_ITEM_IN_USE (`details.presets`) while a preset uses the style. */
export function deleteStyleItem(api: ApiLike, id: string): Promise<void> { return api.delete<void>(`/subtitle-style-library/${enc(id)}`); }

export function styleFontPath(id: string): string { return `/subtitle-style-library/${enc(id)}/content`; }

export function fetchStyleFont(api: ApiLike, id: string): Promise<Blob> { return api.getBlob(styleFontPath(id)); }

/** Save a video draft's subtitle style (presentation fields and font) into the library. */
export function styleFromSource(api: ApiLike, projectId: string, input: { sourceId: string; style: SubtitleStyle; name: string }): Promise<SubtitleStyleLibraryItem> {
  return api.post<SubtitleStyleLibraryItem>("/subtitle-style-library/from-source", { source_id: input.sourceId, style: input.style, name: input.name.trim() }, { projectId });
}
