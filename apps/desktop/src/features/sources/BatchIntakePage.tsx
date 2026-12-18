import { useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { IntakeItem } from "@/lib/api/types";
import { useResource, toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useCurrentProject } from "@/features/projects/project-store";
import { listPresets } from "@/features/presets/api";
import { startBatch } from "@/features/jobs/api";
import { createBatch } from "./api";
import { toEnvelope, type BatchRouteState } from "./batch-route-state";
import { intakeOutcomeLabel, parseUrlLines, validateRows, type IntakeRow } from "./intake-rows";

let nextRow = 0;
const rowOf = (kind: IntakeRow["kind"], value: string): IntakeRow => ({ id: `row-${++nextRow}`, kind, value, error: null });

export function BatchIntakePage() {
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const native = useNative();
  const navigate = useNavigate();
  const presets = useResource(() => listPresets(api), [api, generation]);
  const pasteId = useId();
  const presetId = useId();
  const [batchName, setBatchName] = useState("");
  const [paste, setPaste] = useState("");
  const [rows, setRows] = useState<IntakeRow[]>([]);
  const [serverRowErrors, setServerRowErrors] = useState<Record<string, string>>({});
  const [preset, setPreset] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  const validated = useMemo(() => validateRows(rows).map((r) => ({ ...r, error: r.error ?? serverRowErrors[r.id] ?? null })), [rows, serverRowErrors]);
  const blocked = validated.length === 0 || validated.some((r) => r.error);

  const addRows = (next: IntakeRow[]) => { setRows((rs) => [...rs, ...next]); setServerRowErrors({}); };
  async function submit() {
    if (blocked || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setServerRowErrors({});
    const sent = validated;
    try {
      const created = await createBatch(api, project.id, { name: batchName.trim() || null, inputs: sent.map((r) => ({ kind: r.kind, value: r.value.trim() })), preset_id: preset || null });
      const state: BatchRouteState = { intakeItems: created.items };
      try { state.startResult = await startBatch(api, project.id, created.batch.id, { downloadOnly: true }); }
      catch (e) { state.startError = toEnvelope(toApiError(e)); }
      navigate(paths.batch(project.id, created.batch.id), { state });
    } catch (e) {
      const err = toApiError(e);
      const items = Array.isArray(err.details?.items) ? (err.details!.items as IntakeItem[]) : null;
      const byRow: Record<string, string> = {};
      if (items) for (const item of items) { const row = sent[item.index]; if (row) byRow[row.id] = intakeOutcomeLabel(item); }
      for (const [key, messages] of Object.entries(err.fieldErrors)) {
        const m = /^body\.inputs\.(\d+)/.exec(key);
        const row = m ? sent[Number(m[1])] : undefined;
        if (row) byRow[row.id] = messages.join(" ");
      }
      setServerRowErrors(byRow);
      if (Object.keys(byRow).length === 0) setError(err);
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <>
    <Link className="text-link back-button" to={paths.project(project.id)}>← {project.name}</Link>
    <div className="page-heading"><div><div className="eyebrow">NEW BATCH</div><h1>Add videos</h1><p>Paste Bilibili or Douyin links, or add video files from this computer.</p></div></div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    <section className="editor-section">
      <label className="form-label" htmlFor={`${pasteId}-name`}>Batch name (optional)</label>
      <input className="form-input" id={`${pasteId}-name`} maxLength={120} value={batchName} onChange={(e) => setBatchName(e.target.value)} placeholder="Batch 1, Batch 2… when left blank" />
      <label className="form-label" htmlFor={pasteId}>Paste links</label>
      <textarea id={pasteId} className="form-input paste-box" rows={4} value={paste} onChange={(e) => setPaste(e.target.value)} placeholder="One link per line" />
      <div className="heading-actions">
        <button type="button" className="button secondary" disabled={!paste.trim()} onClick={() => { addRows(parseUrlLines(paste).map((v) => rowOf("url", v))); setPaste(""); }}>Add links</button>
        <button type="button" className="button secondary" onClick={() => { void native.pickVideoFiles().then((files) => addRows(files.map((f) => rowOf("file", f)))).catch((e: unknown) => setError(toApiError(e))); }}>Add video files…</button>
      </div>
    {validated.length > 0 && <div className="table-scroll">
      <table className="intake-table" aria-label="Inputs">
        <thead><tr><th>#</th><th>Type</th><th>Source</th><th>Status</th><th /></tr></thead>
        <tbody>{validated.map((r, i) => <tr key={r.id} aria-label={`Row ${i + 1}`} className={r.error ? "has-error" : ""}>
          <td>{i + 1}</td><td>{r.kind === "url" ? "Link" : "File"}</td><td className="intake-value" title={r.value}>{r.value}</td>
          <td>{r.error ? <span className="field-error">{r.error}</span> : <span className="ok-text">Ready</span>}</td>
          <td><button type="button" className="button secondary small" aria-label={`Remove row ${i + 1}`} onClick={() => setRows((rs) => rs.filter((x) => x.id !== r.id))}>Remove</button></td>
        </tr>)}</tbody>
      </table>
    </div>}
      <label className="form-label" htmlFor={presetId}>Pre-fill setup (optional)</label>
      <select id={presetId} className="form-input" value={preset} onChange={(e) => setPreset(e.target.value)}>
        <option value="">No preset — set up each video after download</option>
        {(presets.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      <div><button type="button" className="button primary" disabled={blocked || busy} onClick={() => void submit()}>{busy ? "Creating…" : "Download all"}</button></div>
      <p className="field-help">Videos are downloaded first; then open each one to draw its subtitle and logo boxes and start it.</p>
    </section>
  </>;
}
