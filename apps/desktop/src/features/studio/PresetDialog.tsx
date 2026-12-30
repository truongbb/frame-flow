import { useId, useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Field } from "@/components/app/Field";
import { listPresets } from "@/features/presets/api";
import { presetFromDraft } from "@/features/sources/video-setup-model";
import { listVoices, type Voice } from "@/features/voices/api";
import { presetFromSource } from "./library-api";
import { applyLibraryPreset } from "./apply-library-preset";
import { missingPresetModels, voiceByContent } from "./preset-status";
import type { StudioState } from "./studio-store";
import { useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

export interface PresetDialogProps {
  mode: "apply" | "save";
  /** Applying is off while the drafts cannot be edited (a save, a run action or the AI). */
  locked: boolean;
  onClose(): void;
  /** The preset was applied (it is only recorded on the video by the next Save). */
  onApplied?(): void;
}

/** Applies a library preset to the drafts, or saves the current setup as a new preset. */
export function PresetDialog({ mode, locked, onClose, onApplied }: PresetDialogProps) {
  const t = useT();
  const [pending, setPending] = useState(false);
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(mode === "apply" ? "studio.menu.applyTitle" : "studio.menu.saveTitle")}</DialogTitle>
          <DialogDescription>{t(mode === "apply" ? "studio.menu.applyHelp" : "studio.menu.saveHelp")}</DialogDescription>
        </DialogHeader>
        {mode === "apply"
          ? <ApplyPreset locked={locked} pending={pending} onPending={setPending} onClose={onClose} onApplied={onApplied} />
          : <SaveAsPreset pending={pending} onPending={setPending} onClose={onClose} />}
      </DialogContent>
    </Dialog>
  );
}

function ApplyPreset({ locked, pending, onPending, onClose, onApplied }: {
  locked: boolean; pending: boolean; onPending(pending: boolean): void; onClose(): void; onApplied?(): void;
}) {
  const t = useT();
  const id = useId();
  const { api, studio } = useStudioContext();
  const models = useStudio((s) => s.models);
  const presets = useResource(() => listPresets(api), [api]);
  const [presetId, setPresetId] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const chosen = presets.data?.find((p) => p.id === presetId) ?? null;
  const missing = chosen ? missingPresetModels(chosen, models) : [];
  const apply = async () => {
    if (!chosen || pending) return;
    onPending(true); setError(null);
    try {
      await applyLibraryPreset(api, studio, chosen, t);
      onPending(false);
      onApplied?.();
      onClose();
    } catch (e) { setError(toApiError(e)); onPending(false); }
  };
  return <>
    <ErrorBanner error={presets.error} onRetry={() => void presets.reload()} />
    <ErrorBanner error={error} />
    <Field label={t("studio.menu.preset")} htmlFor={id}>
      <NativeSelect id={id} value={presetId} disabled={locked || pending || !presets.data?.length} onChange={(e) => setPresetId(e.target.value)}>
        <option value="">{t(presets.loading ? "studio.menu.loadingPresets" : presets.data && !presets.data.length ? "studio.menu.noPresets" : "studio.menu.choosePreset")}</option>
        {presets.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </NativeSelect>
    </Field>
    {missing.map((m) => <p key={m.area} className="text-sm text-muted">{t("studio.presetChip.modelNotInstalled", { name: m.model_id })}</p>)}
    <DialogFooter>
      <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="button" disabled={locked || pending || !chosen} onClick={() => void apply()}>
        {t("studio.menu.applyAction")}
      </Button>
    </DialogFooter>
  </>;
}

/** The library voice that is this video's reference voice: the waiting clip's source, or the saved clip's twin by content. */
function videoLibraryVoice(s: StudioState, voices: Voice[]): Voice | null {
  if (s.reference.file) return voices.find((v) => v.id === s.reference.libraryVoiceId) ?? null;
  const own = s.localization()?.voice;
  return voiceByContent(voices, own?.reference_sha256, own?.reference_text);
}

function SaveAsPreset({ pending, onPending, onClose }: { pending: boolean; onPending(pending: boolean): void; onClose(): void }) {
  const t = useT();
  const id = useId();
  const { api, studio, projectId, sourceId } = useStudioContext();
  const ready = useStudio((s) => !!s.detail && !!s.extraction.form);
  // The library is read only when the video has a voice that the preset could point to.
  const hasVideoVoice = useStudioSelector((s) => !!s.reference.file || !!s.localization()?.voice.reference_sha256);
  const voices = useResource<Voice[]>(() => (hasVideoVoice ? listVoices(api) : Promise.resolve([])), [api, hasVideoVoice]);
  const [name, setName] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const loaded = voices.data !== undefined && !voices.loading;
  const notInLibrary = hasVideoVoice && loaded && !videoLibraryVoice(studio.getState(), voices.data ?? []);
  const save = async () => {
    const s = studio.getState();
    const form = s.extraction.form;
    if (pending || !loaded || !name.trim() || !s.detail || !form) return;
    onPending(true); setError(null);
    try {
      const draft = { render_spec: s.spec(), localization_settings: s.localization(), extraction_mode: form.mode };
      const voice = hasVideoVoice ? videoLibraryVoice(s, voices.data ?? []) : null;
      const created = await presetFromSource(api, projectId, {
        sourceId, name: name.trim(), preset: presetFromDraft(name.trim(), draft, form, voice?.id ?? null),
      });
      const items = created.created_library_items.map((i) => i.name);
      notify(items.length
        ? `${t("studio.menu.presetSaved", { name: created.preset.name })} ${t("studioLibrary.createdItems", { names: items.join(", ") })}`
        : t("studio.menu.presetSaved", { name: created.preset.name }));
      onPending(false);
      onClose();
    } catch (e) { setError(toApiError(e)); onPending(false); }
  };
  return <form className="contents" onSubmit={(e) => { e.preventDefault(); void save(); }}>
    <ErrorBanner error={voices.error} onRetry={() => void voices.reload()} />
    <ErrorBanner error={error} />
    <Field label={t("studio.menu.presetName")} htmlFor={id}>
      <Input id={id} maxLength={120} disabled={pending} value={name} onChange={(e) => setName(e.target.value)} />
    </Field>
    {notInLibrary && <p className="text-sm text-muted">{t("studio.presetChip.voiceNotInLibrary")}</p>}
    <DialogFooter>
      <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="submit" disabled={pending || !ready || !loaded || !name.trim()}>{t("studio.menu.saveAction")}</Button>
    </DialogFooter>
  </form>;
}
