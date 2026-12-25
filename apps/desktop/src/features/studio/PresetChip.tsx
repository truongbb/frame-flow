import { useMemo, useRef, useState } from "react";
import { useT, type MessageKey } from "@/i18n";
import { errorMessage } from "@/i18n/engine";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Icons } from "@/components/app/icons";
import { cn } from "@/lib/utils";
import { getPreset, listPresets } from "@/features/presets/api";
import { listVoices, type Voice } from "@/features/voices/api";
import { applyLibraryPreset } from "./apply-library-preset";
import { PresetDialog, type PresetDialogProps } from "./PresetDialog";
import {
  chipState, GROUP_PANEL, PRESET_GROUPS, presetGroups, type PresetGroup, type PresetGroups,
} from "./preset-status";
import { useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector, useStudioSpec } from "./use-studio-spec";

const GROUP_LABEL: Record<PresetGroup, MessageKey> = {
  style: "studio.presetChip.groups.style",
  extraction: "studio.presetChip.groups.extraction",
  voice: "studio.presetChip.groups.voice",
  fitting: "studio.presetChip.groups.fitting",
  audio: "studio.presetChip.groups.audio",
};
const PANEL_LABEL = { text: "studio.rail.text", subtitles: "studio.rail.subtitles", audio: "studio.rail.audio" } as const;

/** The preset this video follows (the applied one waiting for Save wins over the saved one), compared with the draft. */
function usePresetStatus() {
  const { api } = useStudioContext();
  const presetId = useStudio((s) => s.appliedPresetPending?.preset_id ?? s.detail?.source.preset_id ?? null);
  const revision = useStudio((s) => s.appliedPresetPending ? s.appliedPresetPending.preset_revision : s.detail?.source.preset_revision ?? null);
  const models = useStudio((s) => s.models);
  const extraction = useStudio((s) => s.extraction.form);
  const reference = useStudio((s) => s.reference);
  const spec = useStudioSpec();
  const localization = useStudioSelector((s) => s.localization());
  const presets = useResource(() => (presetId ? listPresets(api) : Promise.resolve(null)), [api, presetId]);
  // The library is only read for a preset that points to a voice: its twin's content is what the video's voice is compared with.
  const preset = presetId && presets.data ? presets.data.find((p) => p.id === presetId) ?? "missing" : null;
  const voiceId = preset && preset !== "missing" ? preset.voice?.reference_asset_id ?? null : null;
  const voices = useResource<Voice[] | null>(() => (voiceId ? listVoices(api).catch(() => []) : Promise.resolve(null)), [api, voiceId]);
  const voicesReady = !voiceId || (voices.data !== undefined && !voices.loading);

  const groups: PresetGroups | null = useMemo(() => {
    if (!preset || preset === "missing" || !extraction || !voicesReady) return null;
    return presetGroups({
      preset, spec, localization, extraction, models,
      voiceSha256: localization?.voice.reference_sha256 ?? null,
      hasPendingReference: reference.file !== null,
      pendingLibraryVoiceId: reference.libraryVoiceId,
      presetVoiceSha256: voices.data?.find((v) => v.id === voiceId)?.sha256 ?? null,
    });
  }, [preset, spec, localization, extraction, models, reference, voices.data, voiceId, voicesReady]);
  const state = chipState({ preset_id: presetId, preset_revision: revision }, preset, groups);
  return { presetId, preset: preset === "missing" ? null : preset, state, groups, reload: presets.reload };
}

/** The studio's preset chip: which preset the video follows and how much of it still matches, with the actions around it. */
export function PresetChip() {
  const t = useT();
  const { api, studio, setPanel } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const { presetId, preset, state, groups, reload } = usePresetStatus();
  const locked = useStudioSelector((s, e) => s.detail?.workflow_status === "ai_running" || s.saving || s.busy || e.saving);
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState<PresetDialogProps["mode"] | null>(null);
  /** A dialog opens only after the popover has closed, so the focus is not fought over (as the ⋯ menu does). */
  const afterClose = useRef<(() => void) | null>(null);
  const [reapplying, setReapplying] = useState(false);
  if (!detail) return null;

  const active = typeof state === "object" ? state : null;
  const outdated = active?.outdated ?? false;
  const differs = active?.differs ?? 0;
  const label = state === "none" ? t("studio.presetChip.none")
    : state === "deleted" ? t("studio.presetChip.deleted")
    : active ? t("studio.presetChip.label", { name: active.name }) : t("studio.presetChip.loading");
  const needsAttention = state === "deleted" || outdated;

  const later = (run: () => void) => { afterClose.current = run; setOpen(false); };
  const reapply = async () => {
    if (!presetId || reapplying) return;
    setReapplying(true);
    try {
      // The newest value of the preset, not the one the chip last read.
      const fresh = await getPreset(api, presetId);
      await applyLibraryPreset(api, studio, fresh, t);
      void reload();
      setOpen(false);
    } catch (e) {
      const err = toApiError(e);
      notify(errorMessage(t, err.code, err.message), "error");
      void reload();
    } finally { setReapplying(false); }
  };
  const showReapply = !!preset && (differs > 0 || outdated);

  return <>
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (next) void reload(); }}>
      <PopoverTrigger asChild>
        <Button type="button" variant="ghost" size="sm" className={cn("max-w-72 min-w-0 gap-1.5", state === "none" && "text-muted", needsAttention && "text-warn")}>
          <Icons.preset aria-hidden="true" className="size-4 shrink-0" />
          <span className="truncate">{differs > 0 ? `${label} · ${t.plural("studio.presetChip.differs", differs)}` : label}</span>
          {outdated && <span className="shrink-0 text-warn"><span aria-hidden="true">•</span><span className="sr-only">{t("studio.presetChip.outdated")}</span></span>}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="flex w-96 flex-col gap-3"
        onCloseAutoFocus={() => { const run = afterClose.current; afterClose.current = null; run?.(); }}>
        <div className="flex items-center justify-between gap-2">
          <strong className="min-w-0 truncate text-sm">{label}</strong>
          <Button type="button" variant="outline" size="sm" disabled={locked} onClick={() => later(() => setDialog("apply"))}>
            {t(state === "none" || state === "deleted" ? "studio.menu.applyPreset" : "studio.presetChip.applyOther")}
          </Button>
        </div>
        {state === "deleted" && <p className="m-0 text-sm text-muted">{t("studio.presetChip.deletedNote")}</p>}
        {outdated && <p role="status" className="m-0 text-sm text-warn">{t("studio.presetChip.outdated")}</p>}
        {active && groups && <>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {PRESET_GROUPS.map((g) => {
              const r = groups[g];
              const panel = GROUP_PANEL[g];
              return <li key={g} className="flex items-center gap-2 text-sm">
                <span className="flex-1">{t(GROUP_LABEL[g])}</span>
                <span className={cn(r.status === "differs" ? "text-warn" : "text-muted")}>
                  {t(r.status === "same" ? "studio.presetChip.status.same" : r.status === "differs" ? "studio.presetChip.status.differs" : "studio.presetChip.status.noVoice")}
                  {r.reason === "modelNotInstalled" && <span className="block text-xs">{t("studio.presetChip.reason.modelNotInstalled")}</span>}
                </span>
                <Button type="button" variant="ghost" size="sm" aria-label={t("studio.presetChip.open", { group: t(GROUP_LABEL[g]) })}
                  onClick={() => { setOpen(false); setPanel(panel); }}>
                  {t(PANEL_LABEL[panel as keyof typeof PANEL_LABEL])}<Icons.forward aria-hidden="true" className="size-3.5" />
                </Button>
              </li>;
            })}
          </ul>
          <p className="m-0 text-xs text-muted">{t("studio.presetChip.notCompared")}</p>
          <p className="m-0 text-xs text-muted">{t("studio.presetChip.batchOnly")}</p>
        </>}
        <div className="flex flex-wrap justify-end gap-2">
          {showReapply && <Button type="button" variant="outline" size="sm" disabled={locked || reapplying} onClick={() => void reapply()}>{t("studio.presetChip.reapply")}</Button>}
          <Button type="button" variant="outline" size="sm" onClick={() => later(() => setDialog("save"))}>{t("studio.menu.saveAsPreset")}</Button>
        </div>
      </PopoverContent>
    </Popover>
    {dialog && <PresetDialog mode={dialog} locked={locked} onClose={() => setDialog(null)} onApplied={() => void reload()} />}
  </>;
}
