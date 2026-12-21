import { useEffect, useId, useRef, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError, useResource } from "@/lib/use-resource";
import { listPresetAssets, uploadPresetAsset, usePresetAssetUrl } from "./api";
import { MAX_REFERENCE_TRANSCRIPT, readTranscriptFile, referenceDraftProblem, validateAssetFile, type ReferenceDraft } from "./preset-form";

/** Uploads a watermark image or subtitle font to the saved preset and reports the new asset id. */
export function PresetAssetField({ presetId, kind, label, assetId, onUploaded }: {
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

/** Error text for a failed reference upload (engine field errors first). */
export function referenceUploadMessage(e: unknown): string {
  const err = toApiError(e);
  return Object.values(err.fieldErrors).flat().join(" ") || err.message;
}

/**
 * Reference voice picker. The file and transcript live in the editor (``draft``) so a new preset can collect them
 * before it exists: the editor uploads them right after the first save. On a saved preset "Upload reference voice"
 * uploads at once. The engine normalizes and validates 3–15 seconds; no client decoding can bypass that check.
 */
export function ReferenceVoiceField({ presetId, assetId, onUploaded, draft, onDraftChange, saving = false, onBusyChange }: {
  presetId: string | null; assetId: string | null | undefined; onUploaded(assetId: string): void;
  draft: ReferenceDraft; onDraftChange(next: ReferenceDraft): void; saving?: boolean;
  /** Tells the editor an immediate upload is in flight, so Save is locked until it finishes. */
  onBusyChange?(busy: boolean): void;
}) {
  const api = useApi();
  const id = useId();
  const [busy, setBusyState] = useState(false);
  // The editor remounts this field per preset; a reply for the previous preset must not touch the new one.
  const live = useRef(true);
  const busyRef = useRef(false);
  const onBusyRef = useRef(onBusyChange);
  useEffect(() => { onBusyRef.current = onBusyChange; }, [onBusyChange]);
  // Unmounting mid-upload (provider switched away from F5, route change) must release the editor's Save lock:
  // the late reply is ignored, so nothing else would ever clear it.
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; if (busyRef.current) { busyRef.current = false; onBusyRef.current?.(false); } };
  }, []);
  const setBusy = (value: boolean) => { busyRef.current = value; setBusyState(value); onBusyChange?.(value); };
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState<{ id: string; label: string }[]>([]);
  const url = usePresetAssetUrl(presetId, assetId ?? null);
  // Spec §5.4: references outside 3–15 s (older uploads) are marked "cần thay" in the library.
  const assets = useResource(() => presetId ? listPresetAssets(api, presetId).catch(() => []) : Promise.resolve([]), [api, presetId, uploaded.length, assetId]);
  const needsReplacement = new Set((assets.data ?? []).filter((a) => a.kind === "voice_reference" && a.needs_replacement).map((a) => a.id));
  const base = assetId && !uploaded.some((a) => a.id === assetId) ? [{ id: assetId, label: "Saved reference voice" }, ...uploaded] : uploaded;
  const choices = base.map((a) => needsReplacement.has(a.id) ? { ...a, label: `${a.label} — cần thay` } : a);
  const selectedNeedsReplacement = !!assetId && needsReplacement.has(assetId);
  const locked = busy || saving;
  const update = (patch: Partial<ReferenceDraft>) => onDraftChange({ ...draft, ...patch });
  async function upload() {
    if (!presetId || locked) return;
    const problem = referenceDraftProblem(draft);
    if (problem) { update({ error: problem }); return; }
    const file = draft.file!;
    setBusy(true); update({ error: null });
    try {
      const asset = await uploadPresetAsset(api, presetId, "voice_reference", file, draft.transcript);
      if (!live.current) return;
      setUploaded((a) => [...a, { id: asset.id, label: file.name }]);
      onDraftChange({ file: null, transcript: "", error: null });
      setPlaybackError(null);
      onUploaded(asset.id);
    } catch (e) {
      if (live.current) update({ error: referenceUploadMessage(e) });
    } finally { if (live.current) setBusy(false); }
  }
  async function loadTranscript(file: File | undefined) {
    if (!file) return;
    const result = await readTranscriptFile(file);
    if ("error" in result) update({ error: result.error });
    else update({ transcript: result.text, error: null });
  }
  return <div className="asset-field reference-voice-field">
    <p className="field-help">Upload 3–15 seconds of clear speech and the exact words spoken. Use only voices you have the right to use. The F5 model is licensed for non-commercial use only.</p>
    <label className="form-label" htmlFor={`${id}-select`}>Selected reference voice</label>
    <select id={`${id}-select`} className="form-input" value={assetId ?? ""} disabled={locked} onChange={(e) => { setPlaybackError(null); onUploaded(e.target.value); }}>
      <option value="">No reference voice</option>{choices.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
    </select>
    {selectedNeedsReplacement && <p className="field-error" role="alert">Cần thay: giọng mẫu này nằm ngoài giới hạn 3–15 giây, bước tạo giọng sẽ từ chối. Hãy tải lên một đoạn mới.</p>}
    {url && <audio key={url} controls preload="metadata" src={url} aria-label="Reference voice playback" onError={() => setPlaybackError("This reference voice could not be played. Choose it again or upload it again.")} />}
    {playbackError && <p className="field-error">{playbackError}</p>}
    <label className="form-label" htmlFor={`${id}-file`}>Reference audio</label>
    <input id={`${id}-file`} type="file" accept="audio/*,.wav,.mp3,.flac,.m4a,.ogg" disabled={locked} onChange={(e) => { update({ file: e.target.files?.[0] ?? null, error: null }); e.target.value = ""; }} />
    {draft.file && <p className="field-help">{presetId ? "Ready to upload" : "Uploads when you save the preset"}: {draft.file.name}</p>}
    <div className="field-label-row">
      <label className="form-label" htmlFor={`${id}-text`}>Reference transcript</label>
      <label className="button secondary small file-button">Load from .txt
        <input type="file" accept=".txt,text/plain" className="visually-hidden" aria-label="Load transcript from .txt" disabled={locked}
          onChange={(e) => { void loadTranscript(e.target.files?.[0]); e.target.value = ""; }} />
      </label>
    </div>
    <textarea id={`${id}-text`} aria-describedby={`${id}-count`} className="form-input" value={draft.transcript} maxLength={MAX_REFERENCE_TRANSCRIPT} disabled={locked}
      onChange={(e) => update({ transcript: e.target.value })} />
    <p id={`${id}-count`} className="char-count">{draft.transcript.length} / {MAX_REFERENCE_TRANSCRIPT} characters maximum</p>
    <p className="field-help">File TXT dài sẽ lấy {MAX_REFERENCE_TRANSCRIPT} ký tự đầu. Bạn có thể sửa nội dung trước khi lưu.</p>
    {!presetId && <p className="field-help">The reference voice is uploaded and selected when you save the preset.</p>}
    <div className="reference-voice-actions">
      {presetId && <button type="button" className="button secondary small" disabled={locked} onClick={() => void upload()}>{busy ? "Uploading…" : "Upload reference voice"}</button>}
      {assetId && <button type="button" className="button danger small" disabled={locked} onClick={() => { setPlaybackError(null); onUploaded(""); }}>Remove reference voice</button>}
    </div>
    {draft.error && <p className="field-error" role="alert">{draft.error}</p>}
  </div>;
}
