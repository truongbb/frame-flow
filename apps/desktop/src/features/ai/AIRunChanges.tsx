import { useState } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { formatDurationMs, formatUtc } from "@/lib/format";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import {
  listAIContentChanges, revertAIContentChange, type AIContentChange, type AIContentRow,
} from "./ai-api";

function timestamp(ms: number) {
  return `${formatDurationMs(ms)}.${String(ms % 1000).padStart(3, "0")}`;
}

function displayFields(row: AIContentRow | undefined): Record<string, string> {
  if (!row) return {};
  return {
    "Source text": row.source_text ?? "",
    "Translated text": row.translated_text ?? "",
    "Spoken text": row.spoken_text ?? "",
    Timing: `${timestamp(row.start_ms)} – ${timestamp(row.end_ms)}`,
    "Voice enabled": row.voice_enabled ? "Yes" : "No",
    Review: row.review_status?.replaceAll("_", " ") ?? "",
    Translation: row.translation_status?.replaceAll("_", " ") ?? "",
  };
}

function ContentDiff({ change }: { change: AIContentChange }) {
  const before = new Map(change.before.map((row) => [row.id, row]));
  const after = new Map(change.after.map((row) => [row.id, row]));
  const ids = new Set([...before.keys(), ...after.keys()]);
  const diffs = [...ids].flatMap((id) => {
    const oldRow = before.get(id);
    const newRow = after.get(id);
    const previous = displayFields(oldRow);
    const next = displayFields(newRow);
    const fields = [...new Set([...Object.keys(previous), ...Object.keys(next)])]
      .filter((field) => (previous[field] ?? "") !== (next[field] ?? ""));
    return fields.length ? [{ id, previous, next, fields, label: oldRow && newRow ? "Edited" : newRow ? "Added" : "Removed" }] : [];
  });

  if (!diffs.length) return <p className="muted">No text, timing, voice or status differences.</p>;
  return <ul className="ai-content-diffs">
    {diffs.map(({ id, previous, next, fields, label }) => <li key={id}>
      <p className="muted" title={id}>{label} {change.kind === "segments" ? "subtitle" : "utterance"}</p>
      <table className="ai-content-diff">
        <thead><tr><th scope="col">Field</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
        <tbody>{fields.map((field) => <tr key={field}>
          <th scope="row">{field}</th><td>{previous[field] || "—"}</td><td>{next[field] || "—"}</td>
        </tr>)}</tbody>
      </table>
    </li>)}
  </ul>;
}

function ChangeCard({ change, canRevert, reverted, onConfirm }: {
  change: AIContentChange;
  canRevert: boolean;
  reverted: boolean;
  onConfirm(): void;
}) {
  const [expanded, setExpanded] = useState(false);
  const kind = change.kind === "segments" ? "Subtitles" : "Speech plan";
  return <details onToggle={(event) => setExpanded(event.currentTarget.open)}>
    <summary>{kind} · {change.reverts_command_id ? "Reverted by user" : formatUtc(change.created_at)}</summary>
    {expanded && <div className="ai-change-card">
      {change.reason && <p>{change.reason}</p>}
      {change.evidence_ids.length > 0 && <p className="muted">Evidence · {change.evidence_ids.join(", ")}</p>}
      <ContentDiff change={change} />
      {reverted && <span className="muted">This change was reverted.</span>}
      {canRevert && !reverted && change.actor === "ai" && (change.before.length > 0 || change.after.length > 0) &&
        <button type="button" className="button secondary small" onClick={onConfirm}>Revert change</button>}
    </div>}
  </details>;
}

export function AIRunChanges({
  api, projectId, runId, changeCount, runState, editorRevision, canRevert, onBusy, onSourceChange,
}: {
  api: ApiLike;
  projectId: string;
  runId: string;
  changeCount: number;
  runState: string;
  editorRevision: number;
  canRevert: boolean;
  onBusy(busy: boolean): void;
  onSourceChange(): void;
}) {
  const history = useResource(() => listAIContentChanges(api, projectId, runId), [api, projectId, runId, changeCount, runState]);
  const [confirmation, setConfirmation] = useState<AIContentChange | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const changes = history.data?.changes ?? [];
  const reverted = new Set(changes.map((change) => change.reverts_command_id));

  async function revert() {
    if (!confirmation || !canRevert || pending) return;
    setError(null);
    setPending(true);
    onBusy(true);
    try {
      await revertAIContentChange(api, projectId, runId, confirmation.command_id, editorRevision);
      onSourceChange();
      await history.reload();
      notify("AI change reverted.");
    } catch (e) {
      setError(toApiError(e));
    } finally {
      setPending(false);
      onBusy(false);
      setConfirmation(null);
    }
  }

  return <section className="ai-content-history">
    <h3>Content changes</h3>
    <ErrorBanner error={history.error} onRetry={() => void history.reload()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {history.loading && !history.data && <p role="status">Loading content changes…</p>}
    {history.data && changes.length === 0 && <p className="muted">No saved subtitle or speech changes.</p>}
    {changes.map((change) => <ChangeCard key={change.command_id} change={change} reverted={reverted.has(change.command_id)}
      canRevert={canRevert && !history.loading && !history.error} onConfirm={() => setConfirmation(change)} />)}
    {confirmation && (canRevert || pending) && <ConfirmDialog title="Revert AI change" confirmLabel="Revert change" pending={pending}
      message="Restore the content from before this change? The engine checks that the affected content still matches the saved AI change."
      onCancel={() => setConfirmation(null)} onConfirm={() => void revert()} />}
  </section>;
}
