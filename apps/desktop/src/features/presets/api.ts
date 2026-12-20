import { useEffect, useState } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import { useApi } from "@/lib/api/context";
import type { Preset, PresetAsset, PresetUpdate, PresetValue } from "@/lib/api/types";

const enc = encodeURIComponent;
// Presets are app-wide: no project header.
export function listPresets(api: ApiLike): Promise<Preset[]> { return api.get<Preset[]>("/presets"); }
export function getPreset(api: ApiLike, id: string): Promise<Preset> { return api.get<Preset>(`/presets/${enc(id)}`); }
export function createPreset(api: ApiLike, value: PresetValue): Promise<Preset> { return api.post<Preset>("/presets", value); }
export function updatePreset(api: ApiLike, id: string, expectedRevision: number, value: PresetValue): Promise<Preset> {
  const body: PresetUpdate = { expected_revision: expectedRevision, value };
  return api.put<Preset>(`/presets/${enc(id)}`, body);
}
export function deletePreset(api: ApiLike, id: string): Promise<void> { return api.delete<void>(`/presets/${enc(id)}`); }
export function uploadPresetAsset(api: ApiLike, presetId: string, kind: "watermark" | "font" | "voice_reference", file: File, transcript?: string): Promise<PresetAsset> {
  const form = new FormData();
  form.append("kind", kind);
  form.append("file", file);
  if (kind === "voice_reference") form.append("transcript", transcript?.trim() ?? "");
  return api.postForm<PresetAsset>(`/presets/${enc(presetId)}/assets`, form);
}
/** The preset's library assets; voice references carry ``needs_replacement`` ("cần thay"). */
export function listPresetAssets(api: ApiLike, presetId: string): Promise<PresetAsset[]> {
  return api.get<PresetAsset[]>(`/presets/${enc(presetId)}/assets`);
}
/**
 * R15: the content route needs the API token, so the image/audio is fetched as a blob and shown through a
 * blob: URL. The Tauri CSP must therefore allow blob: in both img-src and media-src (tauri.conf.json).
 */
export function fetchPresetAssetBlob(api: ApiLike, presetId: string, assetId: string): Promise<Blob> {
  return api.getBlob(`/presets/${enc(presetId)}/assets/${enc(assetId)}/content`);
}
/** Object URL for a preset asset; revoked on change/unmount; null while loading or on error. */
export function usePresetAssetUrl(presetId: string | null, assetId: string | null): string | null {
  const api = useApi();
  const [state, setState] = useState<{ key: string; url: string } | null>(null);
  const key = presetId && assetId ? `${presetId}/${assetId}` : null;
  useEffect(() => {
    if (!presetId || !assetId) return;
    let live = true;
    let url: string | null = null;
    fetchPresetAssetBlob(api, presetId, assetId).then((blob) => {
      if (!live) return;
      url = URL.createObjectURL(blob);
      setState({ key: `${presetId}/${assetId}`, url });
    }, () => undefined);
    // Drop the URL from state as it is revoked, so a re-run never hands a dead blob: URL to <audio>/<img>.
    return () => { live = false; if (url) { const dead = url; URL.revokeObjectURL(dead); setState((s) => (s?.url === dead ? null : s)); } };
  }, [api, presetId, assetId]);
  return key && state?.key === key ? state.url : null;
}
