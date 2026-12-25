import { useId, useState } from "react";
import { Field } from "@/components/app/Field";
import { translate, useT } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { uploadPresetAsset } from "./api";
import { validateAssetFile } from "./preset-form";

/** A native file input styled as an outline button. */
const FILE_INPUT_CLASS = "block w-full min-w-0 text-sm text-muted file:mr-3 file:h-7 file:cursor-pointer file:rounded-md file:border file:border-border-strong file:bg-surface file:px-2.5 file:text-sm file:font-medium file:text-text hover:file:bg-accent-tint disabled:cursor-not-allowed disabled:opacity-50";

/** Uploads a watermark image or subtitle font to the saved preset and reports the new asset id. */
export function PresetAssetField({ presetId, kind, label, assetId, onUploaded }: {
  presetId: string | null; kind: "watermark" | "font"; label: string; assetId: string | null | undefined; onUploaded(assetId: string): void;
}) {
  const api = useApi();
  const t = useT();
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function upload(file: File | undefined) {
    if (!file || !presetId) return;
    const problem = validateAssetFile(kind, file);
    if (problem) { setError(problem); return; }
    setBusy(true); setError(null);
    try { onUploaded((await uploadPresetAsset(api, presetId, kind, file)).id); }
    catch (e) { const err: ApiError = toApiError(e); setError(uploadMessage(err.fieldErrors["body.file"], err.message)); }
    finally { setBusy(false); }
  }
  const accept = kind === "watermark" ? "image/png,image/jpeg,image/webp" : ".ttf,.otf,.ttc";
  return <Field label={label} htmlFor={id} error={error ?? undefined}>
    <input id={id} type="file" accept={accept} className={FILE_INPUT_CLASS} disabled={!presetId || busy} onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} />
    {!presetId && <p className="text-sm text-muted">{t("presets.assets.saveFirst")}</p>}
    {assetId && <p className="text-sm text-muted">{t("presets.assets.inUse")}</p>}
    {busy && <p className="text-sm text-muted" role="status">{t("presets.assets.uploading")}</p>}
  </Field>;
}

const uploadMessage = (fieldErrors: string[] | undefined, message: string) =>
  (fieldErrors?.length ? fieldErrors : [message]).map((text) => engineText(translate, text)).join(" ");
