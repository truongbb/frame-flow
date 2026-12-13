import { useId, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { uploadPresetAsset } from "./api";
import { validateAssetFile } from "./preset-form";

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
