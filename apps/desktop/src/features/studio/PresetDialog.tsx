import { useId, useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/app/Field";
import { createPreset, listPresets } from "@/features/presets/api";
import { presetFromDraft } from "@/features/sources/video-setup-model";
import { useStudio, useStudioContext } from "./StudioContext";

export interface PresetDialogProps {
  mode: "apply" | "save";
  /** Applying is off while the drafts cannot be edited (a save, a run action or the AI). */
  locked: boolean;
  onClose(): void;
}

/** Applies a library preset to the drafts, or saves the current setup as a new preset (VideoSetupPage.tsx:390-422). */
export function PresetDialog({ mode, locked, onClose }: PresetDialogProps) {
  const t = useT();
  const [pending, setPending] = useState(false);
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(mode === "apply" ? "studio.menu.applyTitle" : "studio.menu.saveTitle")}</DialogTitle>
          <DialogDescription>{t(mode === "apply" ? "studio.menu.applyHelp" : "studio.menu.saveHelp")}</DialogDescription>
        </DialogHeader>
        {mode === "apply" ? <ApplyPreset locked={locked} onClose={onClose} /> : <SaveAsPreset pending={pending} onPending={setPending} onClose={onClose} />}
      </DialogContent>
    </Dialog>
  );
}

function ApplyPreset({ locked, onClose }: { locked: boolean; onClose(): void }) {
  const t = useT();
  const id = useId();
  const { api, studio } = useStudioContext();
  const presets = useResource(() => listPresets(api), [api]);
  const [presetId, setPresetId] = useState("");
  const chosen = presets.data?.find((p) => p.id === presetId) ?? null;
  return <>
    <ErrorBanner error={presets.error} onRetry={() => void presets.reload()} />
    <Field label={t("studio.menu.preset")} htmlFor={id}>
      <select id={id} value={presetId} disabled={locked || !presets.data?.length} onChange={(e) => setPresetId(e.target.value)}
        className="h-8 w-full rounded-md border border-border-strong bg-surface px-2 text-base text-text-body disabled:opacity-50">
        <option value="">{t(presets.loading ? "studio.menu.loadingPresets" : presets.data && !presets.data.length ? "studio.menu.noPresets" : "studio.menu.choosePreset")}</option>
        {presets.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </Field>
    <DialogFooter>
      <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="button" disabled={locked || !chosen} onClick={() => { if (chosen) { studio.getState().applyPresetValue(chosen); onClose(); } }}>
        {t("studio.menu.applyAction")}
      </Button>
    </DialogFooter>
  </>;
}

function SaveAsPreset({ pending, onPending, onClose }: { pending: boolean; onPending(pending: boolean): void; onClose(): void }) {
  const t = useT();
  const id = useId();
  const { api, studio } = useStudioContext();
  const ready = useStudio((s) => !!s.detail && !!s.extraction.form);
  const [name, setName] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const save = async () => {
    const s = studio.getState();
    const form = s.extraction.form;
    if (pending || !name.trim() || !s.detail || !form) return;
    onPending(true); setError(null);
    try {
      const draft = { render_spec: s.spec(), localization_settings: s.localization(), extraction_mode: form.mode };
      const created = await createPreset(api, presetFromDraft(name.trim(), draft, s.detail));
      notify(t("studio.menu.presetSaved", { name: created.name }));
      onPending(false);
      onClose();
    } catch (e) { setError(toApiError(e)); onPending(false); }
  };
  return <form className="contents" onSubmit={(e) => { e.preventDefault(); void save(); }}>
    <ErrorBanner error={error} />
    <Field label={t("studio.menu.presetName")} htmlFor={id}>
      <Input id={id} maxLength={120} disabled={pending} value={name} onChange={(e) => setName(e.target.value)} />
    </Field>
    <DialogFooter>
      <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="submit" disabled={pending || !ready || !name.trim()}>{t("studio.menu.saveAction")}</Button>
    </DialogFooter>
  </form>;
}
