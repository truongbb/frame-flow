import type { MusicMode, SourceDetail } from "@/lib/api/types";
import { hasMessage, useT } from "@/i18n";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import type { SetupDraft } from "./video-setup-model";

/** Read-only view of what the AI has set for this video; `onSwitch` hands the settings back to the user (AI review). */
export function AIChosenSettings({ draft, detail, busy = false, onSwitch }: { draft: SetupDraft; detail: SourceDetail; busy?: boolean; onSwitch(): void }) {
  const t = useT();
  const spec = draft.render_spec;
  const voice = draft.localization_settings?.voice;
  const ranByAI = detail.ai_run != null;
  const masks = (spec.masks ?? []).filter((m) => m.enabled);
  const musicLabel = (mode: MusicMode) => {
    const key = `studio.ai.chosen.musicModes.${mode}`;
    return hasMessage(key) ? t(key) : mode;
  };
  const rows: [string, string][] = [];
  if (detail.extraction_config) rows.push([t("studio.ai.chosen.extraction"), detail.extraction_config.mode]);
  if (spec.subtitle_box || masks.length > 0) {
    rows.push([t("studio.ai.chosen.regions"), [spec.subtitle_box ? t("studio.ai.chosen.subtitleRegion") : null,
      masks.length > 0 ? t.plural("studio.ai.chosen.masks", masks.length) : null].filter(Boolean).join(", ")]);
  }
  if (ranByAI) rows.push([t("studio.ai.chosen.textStyle"), t("studio.ai.chosen.fontSize", { size: spec.subtitle_style.font_size_px })]);
  if (voice && (ranByAI || voice.reference_artifact_id)) {
    rows.push([t("studio.ai.chosen.voice"), `${voice.voice_id}${voice.reference_artifact_id ? ` · ${t("studio.ai.chosen.referenceVoice")}` : ""}`]);
  }
  // The AI sets the music mode only through run_separation (AI auto), and only to a separated
  // mix; the default "original" means it has not chosen one.
  if (ranByAI && spec.audio.music_mode !== "original") rows.push([t("studio.ai.chosen.music"), musicLabel(spec.audio.music_mode)]);
  return <Section icon={Icons.ai} title={t("studio.ai.chosen.title")}>
    {rows.length === 0 ? <p className="text-sm text-muted">{t("studio.ai.chosen.none")}</p>
      : <dl className="m-0 flex flex-col gap-1.5">{rows.map(([term, value]) => <div key={term} className="flex gap-3 text-sm">
        <dt className="w-28 shrink-0 text-muted">{term}</dt><dd className="m-0 min-w-0 break-words text-text-body">{value}</dd>
      </div>)}</dl>}
    <Button type="button" variant="outline" className="self-start" disabled={busy} onClick={onSwitch}>{t("studio.ai.chosen.switch")}</Button>
  </Section>;
}
