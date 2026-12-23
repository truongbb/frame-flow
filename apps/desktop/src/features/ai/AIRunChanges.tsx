import { useId, useState } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { formatDurationMs, formatUtc } from "@/i18n/format";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { translate, useLocale, useT, type Locale, type MessageKey } from "@/i18n";
import { Button } from "@/components/ui/button";
import {
  listAIContentChanges, revertAIContentChange, type AIContentChange, type AIContentRow,
} from "./ai-api";

type FieldId = "source" | "translated" | "spoken" | "timing" | "voice" | "review" | "translation";
const FIELDS: FieldId[] = ["source", "translated", "spoken", "timing", "voice", "review", "translation"];
const ROW_LABEL: Record<"subtitle" | "utterance", Record<"edited" | "added" | "removed", MessageKey>> = {
  subtitle: { edited: "studio.ai.changes.rows.subtitleEdited", added: "studio.ai.changes.rows.subtitleAdded", removed: "studio.ai.changes.rows.subtitleRemoved" },
  utterance: { edited: "studio.ai.changes.rows.utteranceEdited", added: "studio.ai.changes.rows.utteranceAdded", removed: "studio.ai.changes.rows.utteranceRemoved" },
};

function timestamp(ms: number, locale: Locale) {
  return `${formatDurationMs(ms, locale)}.${String(ms % 1000).padStart(3, "0")}`;
}

/** A row's compared values. Engine statuses are shown as received (underscores as spaces). */
function displayFields(row: AIContentRow | undefined, locale: Locale): Partial<Record<FieldId, string>> {
  if (!row) return {};
  return {
    source: row.source_text ?? "",
    translated: row.translated_text ?? "",
    spoken: row.spoken_text ?? "",
    timing: `${timestamp(row.start_ms, locale)} – ${timestamp(row.end_ms, locale)}`,
    voice: translate(row.voice_enabled ? "studio.ai.changes.yes" : "studio.ai.changes.no"),
    review: row.review_status?.replaceAll("_", " ") ?? "",
    translation: row.translation_status?.replaceAll("_", " ") ?? "",
  };
}

function ContentDiff({ change }: { change: AIContentChange }) {
  const t = useT();
  const { locale } = useLocale();
  const before = new Map(change.before.map((row) => [row.id, row]));
  const after = new Map(change.after.map((row) => [row.id, row]));
  const ids = new Set([...before.keys(), ...after.keys()]);
  const unit = change.kind === "segments" ? "subtitle" : "utterance";
  const diffs = [...ids].flatMap((id) => {
    const oldRow = before.get(id);
    const newRow = after.get(id);
    const previous = displayFields(oldRow, locale);
    const next = displayFields(newRow, locale);
    const fields = FIELDS.filter((field) => (field in previous || field in next) && (previous[field] ?? "") !== (next[field] ?? ""));
    const kind = oldRow && newRow ? "edited" : newRow ? "added" : "removed";
    return fields.length ? [{ id, previous, next, fields, label: ROW_LABEL[unit][kind] }] : [];
  });

  if (!diffs.length) return <p className="m-0 text-sm text-muted">{t("studio.ai.changes.noDiff")}</p>;
  return <ul className="m-0 flex list-none flex-col gap-3 p-0">
    {diffs.map(({ id, previous, next, fields, label }) => <li key={id} className="flex flex-col gap-1">
      <p className="m-0 text-sm text-muted" title={id}>{t(label)}</p>
      <table className="w-full table-fixed border-collapse text-sm">
        <thead><tr className="text-left text-muted">
          <th scope="col" className="border-b border-border p-1 font-medium">{t("studio.ai.changes.field")}</th>
          <th scope="col" className="border-b border-border p-1 font-medium">{t("studio.ai.changes.before")}</th>
          <th scope="col" className="border-b border-border p-1 font-medium">{t("studio.ai.changes.after")}</th>
        </tr></thead>
        <tbody>{fields.map((field) => <tr key={field} className="align-top">
          <th scope="row" className="border-b border-border p-1 text-left font-medium text-muted-strong">{t(`studio.ai.changes.fields.${field}`)}</th>
          <td className="border-b border-border p-1 break-words">{previous[field] || "—"}</td>
          <td className="border-b border-border p-1 break-words">{next[field] || "—"}</td>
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
  const t = useT();
  const { locale } = useLocale();
  const [expanded, setExpanded] = useState(false);
  const kind = t(change.kind === "segments" ? "studio.ai.changes.kindSubtitles" : "studio.ai.changes.kindSpeech");
  return <details className="rounded-md border border-border" onToggle={(event) => setExpanded(event.currentTarget.open)}>
    <summary className="cursor-pointer px-2.5 py-1.5 text-sm font-medium text-text">
      {kind} · {change.reverts_command_id ? t("studio.ai.changes.revertedByUser") : formatUtc(change.created_at, locale)}
    </summary>
    {expanded && <div className="flex flex-col gap-2 border-t border-border p-2.5 text-sm text-text-body">
      {change.reason && <p className="m-0">{change.reason}</p>}
      {change.evidence_ids.length > 0 && <p className="m-0 text-muted">{t("studio.ai.changes.evidence", { ids: change.evidence_ids.join(", ") })}</p>}
      <ContentDiff change={change} />
      {reverted && <span className="text-muted">{t("studio.ai.changes.reverted")}</span>}
      {canRevert && !reverted && change.actor === "ai" && (change.before.length > 0 || change.after.length > 0) &&
        <Button type="button" variant="outline" size="sm" className="self-start" onClick={onConfirm}>{t("studio.ai.changes.revert")}</Button>}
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
  const t = useT();
  const headingId = useId();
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
      notify(translate("studio.ai.changes.revertedToast"));
    } catch (e) {
      setError(toApiError(e));
    } finally {
      setPending(false);
      onBusy(false);
      setConfirmation(null);
    }
  }

  return <section className="flex flex-col gap-2" aria-labelledby={headingId}>
    <h3 id={headingId} className="m-0 text-base font-semibold text-text-strong">{t("studio.ai.changes.title")}</h3>
    <ErrorBanner error={history.error} onRetry={() => void history.reload()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {history.loading && !history.data && <p role="status" className="m-0 text-sm text-muted">{t("studio.ai.changes.loading")}</p>}
    {history.data && changes.length === 0 && <p className="m-0 text-sm text-muted">{t("studio.ai.changes.empty")}</p>}
    {changes.map((change) => <ChangeCard key={change.command_id} change={change} reverted={reverted.has(change.command_id)}
      canRevert={canRevert && !history.loading && !history.error} onConfirm={() => setConfirmation(change)} />)}
    <ConfirmDialog open={!!confirmation && (canRevert || pending)} title={t("studio.ai.changes.revertTitle")} confirmLabel={t("studio.ai.changes.revert")}
      cancelLabel={t("common.cancel")} pending={pending} message={t("studio.ai.changes.revertMessage")}
      onCancel={() => setConfirmation(null)} onConfirm={() => void revert()} />
  </section>;
}
