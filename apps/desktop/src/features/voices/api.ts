import type { ApiLike } from "@/lib/api/api-like";
import type { Voice, VoiceUpdate } from "@/lib/api/types";

const enc = encodeURIComponent;

export type { Voice };

// Voices are app-wide: no project header.
export function listVoices(api: ApiLike): Promise<Voice[]> { return api.get<Voice[]>("/voices"); }

export function createVoice(api: ApiLike, input: { file: File; name: string; transcript: string }): Promise<Voice> {
  const form = new FormData();
  form.append("file", input.file);
  form.append("name", input.name.trim());
  form.append("transcript", input.transcript.trim());
  return api.postForm<Voice>("/voices", form);
}

export function updateVoice(api: ApiLike, id: string, update: VoiceUpdate): Promise<Voice> {
  return api.put<Voice>(`/voices/${enc(id)}`, { name: update.name.trim(), transcript: update.transcript.trim() });
}

export function deleteVoice(api: ApiLike, id: string): Promise<void> { return api.delete<void>(`/voices/${enc(id)}`); }

/** The content route needs the API token, so the clip is fetched as a blob (shown through a blob: URL). */
export function fetchVoiceBlob(api: ApiLike, id: string): Promise<Blob> { return api.getBlob(`/voices/${enc(id)}/content`); }
