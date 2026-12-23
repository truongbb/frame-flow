import { useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { GlossaryEditor, glossaryFromRows, glossaryRowErrors, rowsFromGlossary } from "@/features/presets/GlossaryEditor";
import { useT } from "@/i18n";
import type { EditorState, LocalizationSettings, MusicMode, RenderSpecValue } from "@/lib/api/types";
import { deepEqual } from "./model";
import { useMediaUrl } from "./preview/useMediaUrl";

// The audio and voice controls shared by the studio's Audio panel and the editor's AudioInspector. Each one reports a
// change; the caller writes it to whichever draft it edits.

type Audio = NonNullable<RenderSpecValue["audio"]>;
const SELECT = "h-7 w-full rounded-md border border-border-strong bg-surface px-2 text-sm text-text-body disabled:opacity-50";
const MUSIC_MODES: MusicMode[] = ["original", "background_only", "background_plus_vocals"];
const VOLUMES = [["original_volume", "studio.audio.originalVolume", 2], ["voice_volume", "studio.audio.voiceVolume", 2],
  ["vocals_volume", "studio.audio.vocalsVolume", 1]] as const;

/** Plays the whole generated voice track; a failed load can be retried. */
export function VoiceTrackPlayer({ projectId, artifactId }: { projectId: string; artifactId: string }) {
  const t = useT();
  const media = useMediaUrl(projectId, artifactId);
  return <div className="flex flex-col items-start gap-2">
    {media.url
      ? <audio src={media.url} controls preload="metadata" aria-label={t("studio.audio.fullTrack")} className="w-full" />
      : <p className="text-sm text-muted">{media.error ? t("studio.audio.loadFailed") : t("studio.audio.loadingAudio")}</p>}
    {media.error && <Button type="button" variant="outline" size="sm" onClick={() => void media.renew()}>
      <Icons.retry aria-hidden="true" />{t("studio.audio.retryAudio")}
    </Button>}
  </div>;
}

/** Music mode and volumes. The modes that need separated audio are off while it is `missing`; `key` coalesces volume edits in undo. */
export function AudioMixFields({ audio, separation, disabled = false, onChange }: {
  audio: Audio; separation: EditorState["dependencies"]["separation"]; disabled?: boolean; onChange(patch: Partial<Audio>, key?: string): void;
}) {
  const t = useT();
  const id = useId();
  const missing = separation === "missing";
  return <div className="flex flex-col gap-4">
    <Field label={t("studio.audio.musicMode")} htmlFor={`${id}-mode`} help={missing ? t("studio.audio.needsSeparation") : undefined}>
      <select id={`${id}-mode`} className={SELECT} value={audio.music_mode} aria-describedby={missing ? `${id}-mode-help` : undefined}
        onChange={(e) => onChange({ music_mode: e.target.value as MusicMode })}>
        {MUSIC_MODES.map((m) => <option key={m} value={m} disabled={missing && m !== "original"}>{t(`studio.audio.musicModes.${m}` as const)}</option>)}
        {!MUSIC_MODES.includes(audio.music_mode) && <option value={audio.music_mode}>{audio.music_mode}</option>}
      </select>
    </Field>
    <p className="text-sm text-muted">{t("studio.audio.mixHelp")}</p>
    {VOLUMES.filter(([key]) => key !== "vocals_volume" || audio.music_mode === "background_plus_vocals").map(([key, label, max]) =>
      <div key={key} className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between text-sm">
          <span id={`${id}-${key}`} className="font-medium text-text-strong">{t(label)}</span>
          <span className="text-muted tabular-nums">{t("studio.audio.percent", { value: Math.round(audio[key] * 100) })}</span>
        </div>
        <Slider aria-labelledby={`${id}-${key}`} min={0} max={max} step={0.05} value={[audio[key]]} disabled={disabled}
          onValueChange={([value]) => onChange({ [key]: value }, `audio:${key}`)} />
      </div>)}
  </div>;
}

function Group({ title, help, children }: { title: string; help: string; children: ReactNode }) {
  const id = useId();
  return <div role="group" aria-labelledby={id} className="flex flex-col gap-3 border-t border-border pt-4">
    <div className="flex flex-col gap-1">
      <h3 id={id} className="text-sm font-semibold text-text-strong">{title}</h3>
      <p className="text-sm text-muted">{help}</p>
    </div>
    {children}
  </div>;
}

function Toggle({ label, hint, checked, onChange }: { label: string; hint: string; checked: boolean; onChange(v: boolean): void }) {
  const id = useId();
  return <div className="flex items-center gap-2" title={hint}>
    <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} />
    <label htmlFor={id} className="text-sm text-text-body">{label}</label>
  </div>;
}

/**
 * The glossary's rows. A row that is still empty or a duplicate cannot be part of the glossary, so the rows are kept here
 * and written once they are all valid; a glossary changed elsewhere (undo, discard, a preset) replaces them.
 */
function GlossaryFields({ glossary, onChange }: { glossary: Record<string, string>; onChange(glossary: Record<string, string>): void }) {
  const t = useT();
  const [state, setState] = useState(() => ({ glossary, rows: rowsFromGlossary(glossary) }));
  if (state.glossary !== glossary) {
    setState({ glossary, rows: deepEqual(state.glossary, glossary) ? state.rows : rowsFromGlossary(glossary) });
  }
  const invalid = glossaryRowErrors(state.rows).length > 0;
  return <>
    <GlossaryEditor rows={state.rows} onChange={(rows) => {
      if (glossaryRowErrors(rows).length > 0) { setState({ glossary, rows }); return; }
      const next = glossaryFromRows(rows);
      setState({ glossary: next, rows });
      onChange(next);
    }} />
    {invalid && <p role="alert" className="text-sm text-danger">{t("studio.audio.glossaryInvalid")}</p>}
  </>;
}

/** Voice ids, the translation glossary, and how the voice is fitted to the subtitle times. */
export function VoiceSettingsFields({ settings, onChange }: { settings: LocalizationSettings; onChange(settings: LocalizationSettings): void }) {
  const t = useT();
  const id = useId();
  const [speedInput, setSpeedInput] = useState<string | null>(null);
  const speedInvalid = speedInput !== null && !validSpeed(speedInput);
  const { voice, translation_profile: profile, fitting } = settings;
  const setFitting = (patch: Partial<LocalizationSettings["fitting"]>) => onChange({ ...settings, fitting: { ...fitting, ...patch } });
  return <>
    <Group title={t("studio.audio.voiceIds")} help={t("studio.audio.voiceIdsHelp")}>
      {([["provider", "studio.audio.providerId"], ["model", "studio.audio.model"], ["voice_id", "studio.audio.voiceId"]] as const).map(([key, label]) =>
        <Field key={key} label={t(label)} htmlFor={`${id}-${key}`}>
          <Input id={`${id}-${key}`} className="h-7" value={voice[key]}
            onChange={(e) => onChange({ ...settings, voice: { ...voice, [key]: e.target.value } })} />
        </Field>)}
    </Group>
    <Group title={t("studio.audio.glossary")} help={t("studio.audio.glossaryHelp")}>
      <GlossaryFields glossary={profile.glossary ?? NO_GLOSSARY}
        onChange={(glossary) => onChange({ ...settings, translation_profile: { ...profile, glossary } })} />
    </Group>
    <Group title={t("studio.audio.timing")} help={t("studio.audio.timingHelp")}>
      <Field label={t("studio.audio.maxSpeed")} htmlFor={`${id}-speed`} error={speedInvalid ? t("studio.audio.maxSpeedInvalid") : undefined}>
        <Input id={`${id}-speed`} className="h-7" type="number" min={1} max={1.5} step={0.05} aria-invalid={speedInvalid ? true : undefined}
          value={speedInput ?? fitting.max_speed}
          onChange={(e) => {
            setSpeedInput(e.target.value);
            if (validSpeed(e.target.value)) setFitting({ max_speed: Number(e.target.value) });
          }}
          onBlur={() => setSpeedInput(null)} />
      </Field>
      <Toggle label={t("studio.audio.borrowGaps")} hint={t("studio.audio.borrowGapsHint")} checked={fitting.allow_gap_borrow}
        onChange={(allow_gap_borrow) => setFitting({ allow_gap_borrow })} />
      <Toggle label={t("studio.audio.autoShorten")} hint={t("studio.audio.autoShortenHint")} checked={fitting.auto_shorten}
        onChange={(auto_shorten) => setFitting({ auto_shorten })} />
    </Group>
  </>;
}

const NO_GLOSSARY: Record<string, string> = {};
function validSpeed(text: string): boolean {
  const n = Number(text);
  return text.trim() !== "" && n >= 1 && n <= 1.5;
}
