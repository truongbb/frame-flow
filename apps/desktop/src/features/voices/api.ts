import type { ApiLike } from "@/lib/api/api-like";

const enc = encodeURIComponent;

/**
 * A voice in the app-wide voice library (`GET /voices`).
 * PROVISIONAL: hand-written to match the engine contract; replaced by the generated
 * `components["schemas"]["VoiceView"]` once the API types are regenerated.
 */
export interface Voice {
  id: string;
  name: string;
  transcript: string;
  sha256: string;
  duration_ms: number | null;
  /** The clip is outside 3–15 s or its file is missing: the voice step would reject it. */
  needs_replacement: boolean;
  /** Names of the presets that use this voice. */
  used_by: string[];
  created_at: string;
  updated_at: string;
}

export interface VoiceUpdate { name: string; transcript: string }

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
