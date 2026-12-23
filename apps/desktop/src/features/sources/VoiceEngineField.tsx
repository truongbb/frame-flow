import { useId } from "react";
import { Link } from "react-router";
import { StatusBadge } from "@/components/app/StatusBadge";
import { useT } from "@/i18n";
import type { VoiceEngineStatus } from "@/features/settings/api";
import type { VoiceEngine } from "./api";

export const VOICE_ENGINE_LABEL: Record<VoiceEngine, string> = { vizip: "ViZipVoice", f5: "F5", vieneu: "VieNeu-TTS" };
const ENGINES: VoiceEngine[] = ["vizip", "f5", "vieneu"];
/** An engine this app version does not know is shown by its id. */
const engineLabel = (engine: VoiceEngine): string => VOICE_ENGINE_LABEL[engine] ?? engine;

/** Per-video engine picker; "" follows the Settings engine. Mirrors the Settings > Workflow select. */
export function VoiceEngineField({ value, settingsEngine, applied, engines, busy, onChange }: {
  value: VoiceEngine | null;
  /** The engine Settings would use for a video that follows the default. */
  settingsEngine: VoiceEngine | null;
  /** The engine that will produce this video's voice with the current choice (drives the status text). */
  applied: VoiceEngine;
  engines: VoiceEngineStatus[] | null;
  busy: boolean;
  onChange(engine: VoiceEngine | null): void;
}) {
  const t = useT();
  const id = useId();
  const status = engines?.find((e) => e.engine === applied);
  const ready = status?.status === "ready";
  return <div className="flex flex-col gap-1.5">
    <label className="text-sm font-medium text-text-strong" htmlFor={`${id}-engine`}>{t("studio.audio.engine")}</label>
    <select id={`${id}-engine`} value={value ?? ""} disabled={busy} aria-describedby={status ? `${id}-engine-status` : undefined}
      className="h-7 w-full rounded-md border border-border-strong bg-surface px-2 text-sm text-text-body disabled:opacity-50"
      onChange={(e) => onChange(e.target.value === "" ? null : (e.target.value as VoiceEngine))}>
      <option value="">{settingsEngine ? t("studio.audio.followSettingsEngine", { engine: engineLabel(settingsEngine) }) : t("studio.audio.followSettings")}</option>
      {ENGINES.map((engine) => <option key={engine} value={engine}>{engineLabel(engine)}</option>)}
      {value && !ENGINES.includes(value) && <option value={value}>{engineLabel(value)}</option>}
    </select>
    {status && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span id={`${id}-engine-status`} className="inline-flex">
        <StatusBadge tone={ready ? "ok" : "warn"}>{ready ? t("studio.audio.engineReady") : t("studio.audio.engineNotInstalled")}</StatusBadge>
      </span>
      {!ready && <Link className="text-accent-strong underline-offset-4 hover:underline" to="/settings?section=models">{t("studio.audio.openModels")}</Link>}
    </div>}
    {status && !ready && status.detail && <p className="text-sm text-muted">{status.detail}</p>}
  </div>;
}
