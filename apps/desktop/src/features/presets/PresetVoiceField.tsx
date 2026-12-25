import { useEffect, useId, useState } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { fetchVoiceBlob, listVoices } from "@/features/voices/api";

/** Object URL for a library voice's clip; revoked on change/unmount. `url` is null while loading or on error; `failed` says the clip could not be fetched. */
function useVoiceUrl(voiceId: string | null): { url: string | null; failed: boolean } {
  const api = useApi();
  const [state, setState] = useState<{ key: string; url: string } | null>(null);
  const [failedKey, setFailedKey] = useState<string | null>(null);
  useEffect(() => {
    if (!voiceId) return;
    let live = true;
    let url: string | null = null;
    fetchVoiceBlob(api, voiceId).then((blob) => {
      if (!live) return;
      url = URL.createObjectURL(blob);
      setState({ key: voiceId, url });
    }, () => { if (live) setFailedKey(voiceId); });
    // Drop the URL from state as it is revoked, so a re-run never hands a dead blob: URL to <audio>.
    return () => { live = false; if (url) { const dead = url; URL.revokeObjectURL(dead); setState((s) => (s?.url === dead ? null : s)); } };
  }, [api, voiceId]);
  return { url: voiceId && state?.key === voiceId ? state.url : null, failed: !!voiceId && failedKey === voiceId };
}

/**
 * The preset's voice sample, picked from the voice library ("Giọng mẫu" page). The preset stores the voice's id in
 * `voice.reference_asset_id`; uploading and editing clips happens on the library page, not here.
 */
export function PresetVoiceField({ value, onChange }: { value: string | null | undefined; onChange(voiceId: string | null): void }) {
  const api = useApi();
  const generation = useGeneration();
  const t = useT();
  const id = useId();
  const voices = useResource(() => listVoices(api), [api, generation]);
  const [playbackFailed, setPlaybackFailed] = useState(false);
  const list = voices.data ?? [];
  const selected = value ? list.find((v) => v.id === value) ?? null : null;
  const { url, failed: loadFailed } = useVoiceUrl(selected?.id ?? null);
  // A voice the library no longer holds (or one still loading) keeps its own option, so the select never shows another voice.
  const unlisted = !!value && !selected && (voices.data !== undefined || voices.loading);
  return <div data-slot="preset-voice-field" className="flex flex-col gap-3">
    <p className="text-sm text-muted">{t("presets.editor.voiceHelp")}</p>
    <ErrorBanner error={voices.error} onRetry={() => void voices.reload()} />
    <Field label={t("presets.editor.voiceSample")} htmlFor={`${id}-select`}>
      <NativeSelect id={`${id}-select`} value={value ?? ""} onChange={(e) => { setPlaybackFailed(false); onChange(e.target.value || null); }}>
        <option value="">{t("presets.editor.voiceNone")}</option>
        {unlisted && <option value={value ?? ""}>{t(voices.data === undefined ? "presets.editor.voiceLoading" : "presets.editor.voiceMissing")}</option>}
        {list.map((v) => <option key={v.id} value={v.id}>{v.needs_replacement ? `${v.name} — ${t("presets.editor.voiceNeedsReplacementTag")}` : v.name}</option>)}
      </NativeSelect>
      {selected?.needs_replacement && <p className="text-sm text-danger" role="alert">{t("presets.editor.voiceNeedsReplacement")}</p>}
      {unlisted && voices.data !== undefined && <p className="text-sm text-danger" role="alert">{t("presets.editor.voiceMissingHelp")}</p>}
      {url && <audio key={url} className="w-full" controls preload="metadata" src={url} aria-label={t("presets.editor.voicePlayback")} onError={() => setPlaybackFailed(true)} />}
      {(playbackFailed || loadFailed) && <p className="text-sm text-danger">{t("presets.editor.voicePlaybackError")}</p>}
    </Field>
    <div>
      <Button asChild variant="outline" size="sm">
        <Link to={paths.voices}><Icons.voice aria-hidden="true" />{t("presets.editor.manageVoices")}</Link>
      </Button>
    </div>
  </div>;
}
