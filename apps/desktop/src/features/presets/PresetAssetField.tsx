import { useEffect, useId, useRef, useState } from "react";
import { Field } from "@/components/app/Field";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { translate, useT } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError, useResource } from "@/lib/use-resource";
import { listPresetAssets, uploadPresetAsset, usePresetAssetUrl } from "./api";
import { MAX_REFERENCE_TRANSCRIPT, readTranscriptFile, referenceDraftProblem, validateAssetFile, type ReferenceDraft } from "./preset-form";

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

/** Error text for a failed reference upload (engine field errors first). */
export function referenceUploadMessage(e: unknown): string {
  const err = toApiError(e);
  return uploadMessage(Object.values(err.fieldErrors).flat(), err.message);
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
  const t = useT();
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
  const [playbackFailed, setPlaybackFailed] = useState(false);
  const [uploaded, setUploaded] = useState<{ id: string; label: string }[]>([]);
  const url = usePresetAssetUrl(presetId, assetId ?? null);
  // Spec §5.4: references outside 3–15 s (older uploads) are marked "needs replacement" ("cần thay") in the library.
  const assets = useResource(() => presetId ? listPresetAssets(api, presetId).catch(() => []) : Promise.resolve([]), [api, presetId, uploaded.length, assetId]);
  const needsReplacement = new Set((assets.data ?? []).filter((a) => a.kind === "voice_reference" && a.needs_replacement).map((a) => a.id));
  const base = assetId && !uploaded.some((a) => a.id === assetId) ? [{ id: assetId, label: t("presets.reference.saved") }, ...uploaded] : uploaded;
  const choices = base.map((a) => needsReplacement.has(a.id) ? { ...a, label: `${a.label} — ${t("presets.reference.needsReplacementTag")}` } : a);
  const selectedNeedsReplacement = !!assetId && needsReplacement.has(assetId);
  const savedTranscript = (assetId && (assets.data ?? []).find((a) => a.id === assetId)?.transcript) || null;
  const locked = busy || saving;
  // With a saved sample the upload form is only for replacing it, so it stays folded until it is wanted or in use.
  const [replacing, setReplacing] = useState(false);
  const formOpen = !assetId || replacing || !!draft.file || draft.transcript !== "" || !!draft.error;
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
      setPlaybackFailed(false);
      setReplacing(false);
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
  const textId = `${id}-text`;
  return <div data-slot="reference-voice-field" className="flex flex-col gap-4">
    <p className="text-sm text-muted">{t("presets.reference.help")}</p>
    <Field label={t("presets.reference.selected")} htmlFor={`${id}-select`}>
      <NativeSelect id={`${id}-select`} value={assetId ?? ""} disabled={locked} onChange={(e) => { setPlaybackFailed(false); onUploaded(e.target.value); }}>
        <option value="">{t("presets.reference.none")}</option>{choices.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
      </NativeSelect>
      {selectedNeedsReplacement && <p className="text-sm text-danger" role="alert">{t("presets.reference.needsReplacement")}</p>}
      {url && <audio key={url} className="w-full" controls preload="metadata" src={url} aria-label={t("presets.reference.playback")} onError={() => setPlaybackFailed(true)} />}
      {playbackFailed && <p className="text-sm text-danger">{t("presets.reference.playbackError")}</p>}
    </Field>
    {assetId && savedTranscript && <div className="flex flex-col gap-1.5">
      <span id={`${id}-saved-text`} className="text-sm font-medium text-text-strong">{t("presets.reference.savedTranscript")}</span>
      <p aria-labelledby={`${id}-saved-text`} role="group" className="max-h-40 overflow-y-auto rounded-md border border-border bg-surface-2 px-3 py-2 text-base whitespace-pre-wrap text-text wrap-anywhere">{savedTranscript}</p>
    </div>}
    {assetId && <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" aria-expanded={formOpen} disabled={locked} onClick={() => {
        if (formOpen) onDraftChange({ file: null, transcript: "", error: null });
        setReplacing(!formOpen);
      }}>{formOpen ? <Icons.close aria-hidden="true" /> : <Icons.upload aria-hidden="true" />}{t(formOpen ? "presets.reference.keepSaved" : "presets.reference.replace")}</Button>
      <Button type="button" variant="destructive" disabled={locked} onClick={() => { setPlaybackFailed(false); setReplacing(false); onUploaded(""); }}>
        <Icons.delete aria-hidden="true" />{t("presets.reference.remove")}
      </Button>
    </div>}
    {formOpen && <>
    <Field label={t("presets.reference.audio")} htmlFor={`${id}-file`}>
      <input id={`${id}-file`} type="file" accept="audio/*,.wav,.mp3,.flac,.m4a,.ogg" className={FILE_INPUT_CLASS} disabled={locked}
        onChange={(e) => { update({ file: e.target.files?.[0] ?? null, error: null }); e.target.value = ""; }} />
      {draft.file && <p className="text-sm text-muted">{t(presetId ? "presets.reference.readyToUpload" : "presets.reference.uploadsOnSave", { name: draft.file.name })}</p>}
    </Field>
    <Field label={t("presets.reference.transcript")} htmlFor={textId} help={t("presets.reference.longTxt", { max: MAX_REFERENCE_TRANSCRIPT })}>
      <Textarea id={textId} aria-describedby={`${id}-count ${textId}-help`} value={draft.transcript} maxLength={MAX_REFERENCE_TRANSCRIPT} disabled={locked}
        onChange={(e) => update({ transcript: e.target.value })} />
      <div className="flex items-center justify-between gap-2">
        <p id={`${id}-count`} className="text-sm text-muted tabular-nums">{t("presets.reference.count", { count: draft.transcript.length, max: MAX_REFERENCE_TRANSCRIPT })}</p>
        <Button asChild variant="outline" size="sm" className="cursor-pointer has-focus-visible:ring-2 has-focus-visible:ring-accent/40">
          <label>{t("presets.reference.loadTxt")}
            <input type="file" accept=".txt,text/plain" className="sr-only" aria-label={t("presets.reference.loadTxtLabel")} disabled={locked}
              onChange={(e) => { void loadTranscript(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
        </Button>
      </div>
    </Field>
    {!presetId && <p className="text-sm text-muted">{t("presets.reference.uploadedOnSave")}</p>}
    {presetId && <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" disabled={locked} onClick={() => void upload()}>
        <Icons.upload aria-hidden="true" />{busy ? t("presets.assets.uploading") : t("presets.reference.upload")}
      </Button>
    </div>}
    </>}
    {draft.error && <p className="text-sm text-danger" role="alert">{draft.error}</p>}
  </div>;
}
