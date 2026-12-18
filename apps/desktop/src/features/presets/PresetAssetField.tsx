import { useId, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { uploadPresetAsset, usePresetAssetUrl } from "./api";
import { validateAssetFile } from "./preset-form";

/** Uploads a watermark image or subtitle font to the saved preset and reports the new asset id. */
export function PresetAssetField({ presetId, kind, label, assetId, onUploaded }: {
  presetId: string | null; kind: "watermark" | "font" | "voice_reference"; label: string; assetId: string | null | undefined; onUploaded(assetId: string): void;
}) {
  if (kind === "voice_reference") return <ReferenceVoiceField presetId={presetId} assetId={assetId} onUploaded={onUploaded} />;
  return <BasicAssetField presetId={presetId} kind={kind} label={label} assetId={assetId} onUploaded={onUploaded} />;
}

function BasicAssetField({ presetId, kind, label, assetId, onUploaded }: {
  presetId: string | null; kind: "watermark" | "font"; label: string; assetId: string | null | undefined; onUploaded(assetId: string): void;
}) {
  const api = useApi();
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function upload(file: File | undefined) {
    if (!file || !presetId) return;
    const problem = validateAssetFile(kind, file);
    if (problem) { setError(problem); return; }
    setBusy(true); setError(null);
    try { onUploaded((await uploadPresetAsset(api, presetId, kind, file)).id); }
    catch (e) { const err: ApiError = toApiError(e); setError(err.fieldErrors["body.file"]?.join(" ") ?? err.message); }
    finally { setBusy(false); }
  }
  const accept = kind === "watermark" ? "image/png,image/jpeg,image/webp" : ".ttf,.otf,.ttc";
  return <div className="asset-field">
    <label htmlFor={id} className="form-label">{label}</label>
    <input id={id} type="file" accept={accept} disabled={!presetId || busy} onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} />
    {!presetId && <p className="field-help">Save the preset first to upload files</p>}
    {assetId && <p className="field-help">Uploaded file in use</p>}
    {busy && <p className="field-help" role="status">Uploading…</p>}
    {error && <p className="field-error">{error}</p>}
  </div>;
}

/** The engine normalizes and validates 3–15 seconds; no client decoding can bypass that check. */
function ReferenceVoiceField({ presetId, assetId, onUploaded }: { presetId: string | null; assetId: string | null | undefined; onUploaded(assetId: string): void }) {
  const api = useApi();
  const id = useId();
  const [file, setFile] = useState<File | null>(null);
  const [transcript, setTranscript] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState<{ id: string; label: string }[]>([]);
  const url = usePresetAssetUrl(presetId, assetId ?? null);
  const choices = assetId && !uploaded.some((a) => a.id === assetId) ? [{ id: assetId, label: "Saved reference voice" }, ...uploaded] : uploaded;
  async function upload() {
    if (!presetId || busy) return;
    if (!transcript.trim() || transcript.trim().length > 500) { setError("Enter the exact transcript (1–500 characters) heard in the reference audio"); return; }
    if (!file) { setError("Choose a reference audio file (3–15 seconds)"); return; }
    setBusy(true); setError(null);
    try {
      const asset = await uploadPresetAsset(api, presetId, "voice_reference", file, transcript);
      setUploaded((a) => [...a, { id: asset.id, label: file.name }]);
      onUploaded(asset.id);
      setFile(null); setTranscript("");
    } catch (e) {
      const err = toApiError(e);
      setError(Object.values(err.fieldErrors).flat().join(" ") || err.message);
    } finally { setBusy(false); }
  }
  return <div className="asset-field">
    <p className="field-help">Upload 3–15 seconds of clear speech and the exact words spoken. Use only voices you have the right to use. The F5 model is licensed for non-commercial use only.</p>
    <label className="form-label" htmlFor={`${id}-select`}>Selected reference voice</label>
    <select id={`${id}-select`} className="form-input" value={assetId ?? ""} disabled={busy} onChange={(e) => onUploaded(e.target.value)}>
      <option value="">No reference voice</option>{choices.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
    </select>
    {url && <audio controls src={url} aria-label="Reference voice playback" />}
    <label className="form-label" htmlFor={`${id}-file`}>Reference audio</label>
    <input id={`${id}-file`} type="file" accept="audio/*,.wav,.mp3,.flac,.m4a,.ogg" disabled={!presetId || busy} onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(null); }} />
    {file && <p className="field-help">Ready to upload: {file.name}</p>}
    <label className="form-label" htmlFor={`${id}-text`}>Reference transcript</label>
    <textarea id={`${id}-text`} aria-describedby={`${id}-count`} className="form-input" value={transcript} maxLength={500} disabled={!presetId || busy} onChange={(e) => setTranscript(e.target.value)} />
    <p id={`${id}-count`} className="char-count">{transcript.length} / 500 characters maximum</p>
    {!presetId && <p className="field-help">Save the preset first to upload a reference voice</p>}
    <button type="button" className="button secondary small" disabled={!presetId || busy} onClick={() => void upload()}>{busy ? "Uploading…" : "Upload reference voice"}</button>
    {assetId && <button type="button" className="button danger small" disabled={busy} onClick={() => onUploaded("")}>Remove reference voice</button>}
    {error && <p className="field-error" role="alert">{error}</p>}
  </div>;
}
