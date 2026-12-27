import { useId, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useT } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import type { WorkflowMode, WorkflowSettings } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { cn } from "@/lib/utils";
import { toApiError, useResource } from "@/lib/use-resource";
import { listAIConnections, type AIConnection } from "@/features/ai/ai-api";
import { getVoiceEngines, getWorkflowSettings, putWorkflowSettings, type VoiceEngineStatus } from "./api";
import { WORKFLOW_MODES } from "./workflow-modes";

type VoiceEngine = WorkflowSettings["voice_engine"];
/** Engine brand names: the same in every language. */
const VOICE_ENGINE_OPTIONS: { value: VoiceEngine; label: string }[] = [
  { value: "vizip", label: "ViZipVoice" }, { value: "f5", label: "F5" }, { value: "vieneu", label: "VieNeu-TTS" },
];

const inRange = (text: string, min: number, max: number) => /^\d+$/.test(text) && Number(text) >= min && Number(text) <= max;

function WorkflowForm({ saved, connections, engines, enginesFailed, onSaved }: { saved: WorkflowSettings; connections: AIConnection[]; engines: VoiceEngineStatus[]; enginesFailed: boolean; onSaved(next: WorkflowSettings): void }) {
  const api = useApi();
  const t = useT();
  const id = useId();
  const [mode, setMode] = useState<WorkflowMode>(saved.default_mode);
  const savedConnectionId = connections.some((c) => c.id === saved.ai_connection_id) ? (saved.ai_connection_id ?? "") : "";
  const [connectionId, setConnectionId] = useState(savedConnectionId);
  const [voiceEngine, setVoiceEngine] = useState<VoiceEngine>(saved.voice_engine);
  const [turns, setTurns] = useState(String(saved.max_turns));
  const [repairs, setRepairs] = useState(String(saved.max_repairs));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const engine = engines.find((e) => e.engine === voiceEngine);
  const engineReady = engine?.status === "ready";
  const isAI = mode !== "manual";
  // One video can use AI while the default is Manual; its link opens this form with `show=ai`.
  const [params] = useSearchParams();
  const showAI = isAI || params.get("show") === "ai";
  const body: WorkflowSettings = {
    default_mode: mode,
    // Hidden fields keep their saved values, so what was typed before they were hidden is neither saved nor in the way.
    ...(showAI
      ? { ai_connection_id: connectionId || null, max_turns: Number(turns), max_repairs: Number(repairs) }
      : { ai_connection_id: savedConnectionId || null, max_turns: saved.max_turns, max_repairs: saved.max_repairs }),
    voice_engine: voiceEngine,
  };
  const valid = !showAI || inRange(turns, 1, 200) && inRange(repairs, 0, 10) && (!isAI || connectionId !== "");
  const dirty = JSON.stringify(body) !== JSON.stringify({ ...saved, ai_connection_id: savedConnectionId || null });

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || !valid || !dirty) return;
    setBusy(true);
    setError(null);
    try {
      onSaved(await putWorkflowSettings(api, body));
      notify(t("settings.toasts.workflowSaved"));
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  }

  return <form className="flex flex-col gap-5" onSubmit={submit}>
    <div className="flex flex-col gap-2">
      <span className="text-sm font-medium text-text-strong" id={`${id}-mode`}>{t("settings.workflow.defaultMode")}</span>
      <RadioGroup aria-labelledby={`${id}-mode`} value={mode} disabled={busy} onValueChange={(value) => setMode(value as WorkflowMode)} className="grid grid-cols-3 gap-3">
        {WORKFLOW_MODES.map((option) => <label key={option.value} htmlFor={`${id}-${option.value}`}
          className={cn("flex cursor-pointer items-start gap-3 rounded-lg border p-3", mode === option.value ? "border-accent-border bg-accent-tint" : "border-border bg-surface")}>
          <RadioGroupItem id={`${id}-${option.value}`} value={option.value} aria-labelledby={`${id}-${option.value}-label`} aria-describedby={`${id}-${option.value}-help`} className="mt-0.5" />
          <span className="flex flex-col gap-1">
            <span className="text-base font-medium text-text-strong" id={`${id}-${option.value}-label`}>{option.label}</span>
            <span className="text-sm text-muted" id={`${id}-${option.value}-help`}>{option.help}</span>
          </span>
        </label>)}
      </RadioGroup>
    </div>
    <Field label={t("settings.workflow.voiceEngine")} htmlFor={`${id}-voice-engine`}
      labelExtra={engine && <span id={`${id}-voice-engine-status`}>
        <StatusBadge tone={engineReady ? "ok" : "warn"}>{t(engineReady ? "settings.workflow.engineReady" : "settings.workflow.engineMissing")}</StatusBadge>
      </span>}>
      <NativeSelect id={`${id}-voice-engine`} value={voiceEngine} disabled={busy}
        aria-describedby={engine ? `${id}-voice-engine-status` : undefined} onChange={(e) => setVoiceEngine(e.target.value as VoiceEngine)}>
        {VOICE_ENGINE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </NativeSelect>
      {enginesFailed && <p className="text-sm text-muted">{t("settings.workflow.enginesFailed")}</p>}
      {engine && !engineReady && <p className="text-sm text-muted">
        {engine.detail && <span>{engineText(t, engine.detail)}</span>}{" "}
        <Link className="text-accent-strong underline-offset-4 hover:underline" to="/settings?section=models">{t("settings.workflow.openModels")}</Link>
      </p>}
    </Field>
    {/* One row of three fields; each help line sits under its own control, so it never shifts its neighbours. */}
    {showAI && <div className="grid grid-cols-3 items-start gap-4">
      <Field label={t("settings.workflow.connection")} htmlFor={`${id}-connection`} help={isAI && !connectionId ? t("settings.workflow.connectionRequired") : undefined}>
        <NativeSelect id={`${id}-connection`} value={connectionId} required={isAI} disabled={busy}
          aria-describedby={isAI && !connectionId ? `${id}-connection-help` : undefined} onChange={(e) => setConnectionId(e.target.value)}>
          <option value="">{t(isAI ? "settings.workflow.chooseConnection" : "common.screens.none")}</option>
          {connections.map((c) => <option key={c.id} value={c.id}>{c.label} · {c.model}</option>)}
        </NativeSelect>
      </Field>
      <Field label={t("settings.workflow.maxTurns")} htmlFor={`${id}-turns`} help={t("settings.workflow.maxTurnsHelp")}>
        <Input id={`${id}-turns`} type="number" min={1} max={200} step={1} value={turns} disabled={busy} aria-describedby={`${id}-turns-help`} onChange={(e) => setTurns(e.target.value)} />
      </Field>
      <Field label={t("settings.workflow.maxRepairs")} htmlFor={`${id}-repairs`} help={t("settings.workflow.maxRepairsHelp")}>
        <Input id={`${id}-repairs`} type="number" min={0} max={50} step={1} value={repairs} disabled={busy} aria-describedby={`${id}-repairs-help`} onChange={(e) => setRepairs(e.target.value)} />
      </Field>
    </div>}
    <div className="flex items-center gap-3">
      <Button type="submit" size="sm" disabled={busy || !valid || !dirty}>{t("settings.workflow.save")}</Button>
      {busy && <span role="status" className="text-sm text-muted">{t("common.screens.saving")}</span>}
    </div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </form>;
}

export function WorkflowSection({ active = true }: { active?: boolean }) {
  const api = useApi();
  const t = useT();
  const generation = useGeneration();
  const settings = useResource(() => getWorkflowSettings(api), [api, generation]);
  const connections = useResource(() => listAIConnections(api), [api, generation]);
  // Sections stay mounted to preserve edits. Re-probe on tab changes so a Models
  // installation is reflected when the user returns without resetting the form.
  const engines = useResource(() => getVoiceEngines(api), [api, generation, active]);
  const error = settings.error ?? connections.error;
  return <Section icon={Icons.workflow} title={t("settings.workflow.title")}>
    <p className="text-base text-muted">{t("settings.workflow.description")}</p>
    <ErrorBanner error={error} onRetry={() => { void settings.reload(); void connections.reload(); void engines.reload(); }} />
    {(settings.loading || connections.loading) && !error && <LoadingState label={t("settings.workflow.loading")} />}
    {settings.data && connections.data && <WorkflowForm key={`${generation}:${JSON.stringify(settings.data)}`}
      saved={settings.data} connections={connections.data.connections} engines={engines.data?.engines ?? []} enginesFailed={engines.error !== null && engines.error !== undefined} onSaved={settings.setData} />}
  </Section>;
}
