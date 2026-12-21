import { useId } from "react";
import { Link } from "react-router";
import type { VoiceEngineStatus } from "@/features/settings/api";
import type { VoiceEngine } from "./api";

export const VOICE_ENGINE_LABEL: Record<VoiceEngine, string> = { vizip: "ViZipVoice", f5: "F5", vieneu: "VieNeu-TTS" };
const ENGINES: VoiceEngine[] = ["vizip", "f5", "vieneu"];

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
  const id = useId();
  const status = engines?.find((e) => e.engine === applied);
  const ready = status?.status === "ready";
  return <div className="field voice-engine">
    <label className="form-label" htmlFor={`${id}-engine`}>Engine giọng</label>
    <div className="voice-engine-row">
      <select id={`${id}-engine`} className="form-input" value={value ?? ""} disabled={busy} aria-describedby={status ? `${id}-engine-status` : undefined}
        onChange={(e) => onChange(e.target.value === "" ? null : (e.target.value as VoiceEngine))}>
        <option value="">{settingsEngine ? `Theo Settings (${VOICE_ENGINE_LABEL[settingsEngine]})` : "Theo Settings"}</option>
        {ENGINES.map((engine) => <option key={engine} value={engine}>{VOICE_ENGINE_LABEL[engine]}</option>)}
      </select>
      {status && <span className="chip" id={`${id}-engine-status`}>{ready ? "Sẵn sàng" : "Chưa cài"}</span>}
      {status && !ready && <Link className="text-link" to="/settings?section=models">Mở Models</Link>}
    </div>
    {status && !ready && status.detail && <span className="field-help">{status.detail}</span>}
  </div>;
}
