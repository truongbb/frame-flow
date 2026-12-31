import { useId, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { Field } from "@/components/app/Field";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { NativeSelect } from "@/components/app/NativeSelect";
import { PageHeader } from "@/components/app/PageHeader";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { BatchCreate, IntakeItem, Preset, ProviderSettingsView } from "@/lib/api/types";
import { useResource, toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useCurrentProject } from "@/features/projects/project-store";
import { listPresets } from "@/features/presets/api";
import { autoRunLabel, presetOptionLabel } from "@/features/presets/labels";
import { getProviderSettings } from "@/features/settings/api";
import { listVoices } from "@/features/voices/api";
import { startBatch } from "@/features/jobs/api";
import { createBatch } from "./api";
import { toEnvelope, type BatchRouteState } from "./batch-route-state";
import { intakeOutcomeDetail, intakeOutcomeLabel, parseUrlLines, validateRows, type IntakeRow } from "./intake-rows";

/** The preset's own voice setting: the id of a library voice, or null for none. */
const presetVoiceOf = (p: Preset | null): string | null => p?.voice?.reference_asset_id ?? null;

/** The voice step of this preset needs a voice clip to clone (F5 and other reference-based engines). */
function needsVoiceClip(p: Preset | null, providers: ProviderSettingsView[] | null | undefined): boolean {
  const provider = providers?.find((x) => x.role === "tts" && x.provider_id === p?.voice?.provider);
  return !!(provider?.capabilities.requires_reference || provider?.adapter === "f5_local");
}

/** What the chosen preset fills in, in the order a person reads a setup. */
function PresetSummary({ preset, voiceLabel }: { preset: Preset; voiceLabel: string }) {
  const t = useT();
  const rows: [string, string][] = [
    [t("batch.intake.summaryExtraction"), presetOptionLabel("extraction", preset.extraction_defaults?.mode ?? "")],
    [t("batch.intake.summarySubtitleBox"), t(preset.render_spec_defaults?.subtitle_box ? "batch.intake.summarySubtitleBoxSet" : "batch.intake.summarySubtitleBoxUnset")],
    [t("batch.intake.summaryVoice"), voiceLabel],
    [t("batch.intake.summaryMaxSpeed"), t("batch.intake.summaryMaxSpeedValue", { value: preset.fitting?.max_speed ?? "" })],
    [t("batch.intake.summaryAutoRun"), autoRunLabel(preset.auto_run_until)],
    [t("batch.intake.summarySeparation"), presetOptionLabel("separation", preset.separation)],
  ];
  return <section aria-label={t("batch.intake.presetSummary")} className="flex flex-col gap-2 rounded-lg border border-border bg-surface-2 px-4 py-3">
    <h3 className="text-sm font-medium text-text-strong">{t("batch.intake.presetSummary")}</h3>
    <dl className="flex flex-col gap-1 text-sm">
      {rows.map(([label, value]) => <div key={label} className="flex gap-3"><dt className="w-44 shrink-0 text-muted">{label}</dt><dd className="min-w-0 text-text wrap-anywhere">{value}</dd></div>)}
    </dl>
  </section>;
}

let nextRow = 0;
const rowOf = (kind: IntakeRow["kind"], value: string): IntakeRow => ({ id: `row-${++nextRow}`, kind, value, error: null });

export function BatchIntakePage() {
  const t = useT();
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const native = useNative();
  const navigate = useNavigate();
  const presets = useResource(() => listPresets(api), [api, generation]);
  const voices = useResource(() => listVoices(api), [api, generation]);
  const providers = useResource(() => getProviderSettings(api).then((r) => r.providers).catch(() => null), [api, generation]);
  const pasteId = useId();
  const presetId = useId();
  const helpId = useId();
  const voiceId = useId();
  const [batchName, setBatchName] = useState("");
  const [paste, setPaste] = useState("");
  const [rows, setRows] = useState<IntakeRow[]>([]);
  // Per row: the engine's intake item (translated at render) or a field-error text.
  const [serverRowErrors, setServerRowErrors] = useState<Record<string, IntakeItem | string>>({});
  // null follows the app default; "" deliberately opts out for this import.
  const [presetChoice, setPresetChoice] = useState<string | null>(null);
  const preset = presetChoice ?? presets.data?.find((p) => p.is_default)?.id ?? "";
  // The voice picked here for the whole batch: null follows the preset, "" is "no voice", otherwise a library voice id.
  const [voiceChoice, setVoiceChoice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  // Recomputed every render (cheap): validateRows translates through the active locale, so a locale switch re-translates the row messages.
  const validated = validateRows(rows).map((r) => {
    const server = serverRowErrors[r.id];
    const serverText = server === undefined ? null : typeof server === "string" ? server : intakeOutcomeLabel(server);
    const detail = !r.error && server !== undefined && typeof server !== "string" ? intakeOutcomeDetail(server) : null;
    return { ...r, error: r.error ?? serverText, detail };
  });
  const blocked = validated.length === 0 || validated.some((r) => r.error);
  const chosen = (presets.data ?? []).find((p) => p.id === preset) ?? null;
  const presetVoice = presetVoiceOf(chosen);
  const voiceList = voices.data ?? [];
  // A preset voice the library cannot resolve (loading, failed to load, or deleted) is never shown as "no voice".
  const presetVoiceFound = presetVoice !== null && voiceList.some((v) => v.id === presetVoice);
  const presetVoiceLoading = presetVoice !== null && !presetVoiceFound && voices.data === undefined && !voices.error;
  const unresolvedLabel = presetVoiceLoading ? t("batch.intake.summaryVoiceLoading") : voices.error ? t("batch.intake.summaryVoiceUnavailable") : t("presets.editor.voiceMissing");
  const presetVoiceLabel = presetVoice === null ? t("batch.intake.summaryVoiceNone") : presetVoiceFound ? voiceList.find((v) => v.id === presetVoice)!.name : unresolvedLabel;
  // No voice at all once the preset's and this batch's choice are combined.
  const effectiveVoice = voiceChoice === null ? presetVoice : voiceChoice || null;
  const voiceOverride = chosen && voiceChoice !== null && (voiceChoice || null) !== presetVoice ? { voice_id: voiceChoice || null } : null;
  const warnNoVoice = !!chosen && effectiveVoice === null && needsVoiceClip(chosen, providers.data)
    && (chosen.auto_run_until === "voiced" || chosen.auto_run_until === "preview_rendered");

  const defaultPending = presetChoice === null && presets.data === undefined;
  const addRows = (next: IntakeRow[]) => { setRows((rs) => [...rs, ...next]); setServerRowErrors({}); };
  async function submit() {
    if (blocked || defaultPending || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setServerRowErrors({});
    const sent = validated;
    try {
      const body: BatchCreate = { name: batchName.trim() || null, inputs: sent.map((r) => ({ kind: r.kind, value: r.value.trim() })), preset_id: presetChoice === null ? null : presetChoice || null, use_default_preset: presetChoice === null };
      if (voiceOverride) body.voice_override = voiceOverride;
      const created = await createBatch(api, project.id, body);
      const state: BatchRouteState = { intakeItems: created.items };
      try { state.startResult = await startBatch(api, project.id, created.batch.id, { downloadOnly: true }); }
      catch (e) { state.startError = toEnvelope(toApiError(e)); }
      navigate(paths.batch(project.id, created.batch.id), { state });
    } catch (e) {
      const err = toApiError(e);
      const items = Array.isArray(err.details?.items) ? (err.details!.items as IntakeItem[]) : null;
      const byRow: Record<string, IntakeItem | string> = {};
      if (items) for (const item of items) { const row = sent[item.index]; if (row) byRow[row.id] = item; }
      // The engine repeats each rejected item's English message as a body.inputs.N field error; the item wins.
      for (const [key, messages] of Object.entries(err.fieldErrors)) {
        const m = /^body\.inputs\.(\d+)/.exec(key);
        const row = m ? sent[Number(m[1])] : undefined;
        if (row && !(row.id in byRow)) byRow[row.id] = messages.join(" ");
      }
      setServerRowErrors(byRow);
      if (Object.keys(byRow).length === 0) setError(err);
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <div className="flex flex-col gap-6">
    <PageHeader back={{ to: paths.project(project.id), label: project.name }} title={t("batch.intake.title")} description={t("batch.intake.description")} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    <Section icon={Icons.upload} title={t("batch.intake.section")}>
      <Field label={t("batch.intake.name")} htmlFor={`${pasteId}-name`}>
        <Input id={`${pasteId}-name`} maxLength={120} value={batchName} onChange={(e) => setBatchName(e.target.value)} placeholder={t("batch.intake.namePlaceholder")} />
      </Field>
      <Field label={t("batch.intake.paste")} htmlFor={pasteId}>
        <Textarea id={pasteId} rows={4} value={paste} onChange={(e) => setPaste(e.target.value)} placeholder={t("batch.intake.pastePlaceholder")} />
      </Field>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" disabled={!paste.trim()} onClick={() => { addRows(parseUrlLines(paste).map((v) => rowOf("url", v))); setPaste(""); }}>
          <Icons.add aria-hidden="true" />{t("batch.intake.addLinks")}
        </Button>
        <Button type="button" variant="outline" onClick={() => { void native.pickVideoFiles().then((files) => addRows(files.map((f) => rowOf("file", f)))).catch((e: unknown) => setError(toApiError(e))); }}>
          <Icons.file aria-hidden="true" />{t("batch.intake.addFiles")}
        </Button>
      </div>
      {validated.length > 0 && <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-xl table-fixed border-collapse text-base" aria-label={t("batch.intake.inputs")}>
          <thead className="bg-surface-2 text-left text-sm text-muted">
            <tr>
              <th scope="col" className="w-12 px-3 py-2 font-medium">#</th>
              <th scope="col" className="w-24 px-3 py-2 font-medium">{t("batch.intake.columnType")}</th>
              <th scope="col" className="px-3 py-2 font-medium">{t("batch.intake.columnSource")}</th>
              <th scope="col" className="w-64 px-3 py-2 font-medium">{t("batch.intake.columnStatus")}</th>
              <th scope="col" className="w-12 px-3 py-2 font-medium"><span className="sr-only">{t("batch.intake.columnActions")}</span></th>
            </tr>
          </thead>
          <tbody>{validated.map((r, i) => <tr key={r.id} aria-label={t("batch.intake.rowLabel", { n: i + 1 })} className={r.error ? "border-t border-border bg-danger-bg" : "border-t border-border"}>
            <td className="px-3 py-2 text-muted tabular-nums">{i + 1}</td>
            <td className="px-3 py-2">
              <StatusBadge tone="neutral" icon={r.kind === "url" ? Icons.external : Icons.file}>{t(r.kind === "url" ? "batch.intake.kindUrl" : "batch.intake.kindFile")}</StatusBadge>
            </td>
            <td className="truncate px-3 py-2 text-text" title={r.value}>{r.value}</td>
            <td className="px-3 py-2 text-sm">
              {r.error
                ? <span className="inline-flex items-start gap-1.5 text-danger"><Icons.error aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                  <span className="flex min-w-0 flex-col"><span>{r.error}</span>{r.detail && <span className="text-xs break-words text-muted">{r.detail}</span>}</span></span>
                : <span className="inline-flex items-center gap-1.5 text-ok"><Icons.success aria-hidden="true" className="size-3.5 shrink-0" /><span>{t("batch.intake.ready")}</span></span>}
            </td>
            <td className="px-3 py-1 text-right">
              <IconButton icon={Icons.delete} variant="destructive" size="sm" label={t("batch.intake.removeRow", { n: i + 1 })} onClick={() => setRows((rs) => rs.filter((x) => x.id !== r.id))} />
            </td>
          </tr>)}</tbody>
        </table>
      </div>}
      <Field label={t("batch.intake.preset")} htmlFor={presetId}>
        <NativeSelect id={presetId} value={presetChoice === null && presets.data === undefined ? "__default__" : preset}
          onChange={(e) => { setPresetChoice(e.target.value === "__default__" ? null : e.target.value); setVoiceChoice(null); }}>
          {presets.data === undefined && <option value="__default__">{t("batch.intake.defaultPreset")}</option>}
          <option value="">{t("batch.intake.noPreset")}</option>
          {(presets.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.is_default ? t("batch.intake.defaultPresetName", { name: p.name }) : p.name}</option>)}
        </NativeSelect>
      </Field>
      <ErrorBanner error={presets.error} onRetry={() => void presets.reload()} />
      {chosen && <>
        <PresetSummary preset={chosen} voiceLabel={presetVoiceLabel} />
        {voices.error && !voices.data
          ? <p className="text-sm text-muted">{t("batch.intake.voiceLoadError")}</p>
          : <Field label={t("batch.intake.voice")} htmlFor={voiceId} help={t("batch.intake.voiceHelp")}>
            <NativeSelect id={voiceId} aria-describedby={`${voiceId}-help`} disabled={voices.data === undefined}
              value={effectiveVoice && (voiceList.some((v) => v.id === effectiveVoice) || effectiveVoice === presetVoice) ? effectiveVoice : ""} onChange={(e) => setVoiceChoice(e.target.value)}>
              <option value="">{t("batch.intake.voiceNone")}</option>
              {presetVoice !== null && !presetVoiceFound && <option value={presetVoice}>{unresolvedLabel}</option>}
              {voiceList.map((v) => {
                const label = v.id === presetVoice ? t("batch.intake.voiceOfPreset", { name: v.name }) : v.name;
                return <option key={v.id} value={v.id}>{v.needs_replacement ? `${label} — ${t("presets.editor.voiceNeedsReplacementTag")}` : label}</option>;
              })}
            </NativeSelect>
          </Field>}
        {warnNoVoice && <p role="status" className="flex items-start gap-2 rounded-lg border border-warn-border bg-warn-bg px-4 py-3 text-sm text-text">
          <Icons.warning aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warn" />{t("batch.intake.cloneNoVoiceWarning")}
        </p>}
      </>}
      <div className="flex flex-col items-start gap-2">
        <Button type="button" size="lg" disabled={blocked || defaultPending || busy} aria-describedby={helpId} onClick={() => void submit()}>
          <Icons.download aria-hidden="true" />{busy ? t("batch.intake.creating") : t("batch.intake.downloadAll")}
        </Button>
        <p id={helpId} className="text-sm text-muted">{t("batch.intake.help")}</p>
      </div>
    </Section>
  </div>;
}
