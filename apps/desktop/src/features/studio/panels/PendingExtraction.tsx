import { useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { isDirty } from "@/features/editor/model";
import { cancelJob } from "@/features/jobs/api";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import type { PanelAction } from "./SubtitlesPanel";

/** A finished extraction waiting to replace the current subtitles (ExtractionSetupPage.tsx:130-171), or the note that
 *  the current subtitles are active. */
export function PendingExtraction({ action }: { action: PanelAction }) {
  const t = useT();
  const { api, projectId, studio } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  // Like the panel fieldset: nothing is requested while a save runs, a run action starts or the AI holds the video.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  // The studio store's run actions also skip while a video action starts: never offer a click that would be dropped.
  const videoBusy = useStudio((s) => !!s.video.busy);
  // The new subtitles reach the studio by re-reading the editor, which keeps an unsaved draft rather than replace it:
  // activating then would leave the old lines on screen against a newer server. So unsaved edits are saved first.
  const editorDirty = useEditorState((e) => !!e.history && isDirty(e.history.present));
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  if (!detail) return null;
  const source = detail.source;
  const pending = detail.pending_extraction ?? null;
  const disabled = studioBlocked || editorSaving || action.busy;

  // The studio is busy until the editor shows the new lines, so nothing edits or saves the old draft meanwhile.
  const use = async () => {
    setNotice(null); setError(null);
    const result = await studio.getState().activatePendingExtraction();
    if (result.notice) setNotice(t(result.notice));
    if (result.error) setError(result.error);
  };
  const keep = (jobId: string) => action.run(async () => {
    setNotice(null); setError(null);
    try { await cancelJob(api, projectId, jobId); } catch (e) {
      const err = toApiError(e);
      if (err.code === "REVISION_CONFLICT") setNotice(t("studio.subtitles.pending.changed")); else setError(err);
    }
    await studio.getState().reloadDetail();
  });

  return <>
    {notice && <p role="alert" className="rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-sm text-text-body">{notice}</p>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {pending && <section aria-label={t("studio.subtitles.pending.label")}
      className="flex flex-col gap-3 rounded-lg border border-warn-border bg-warn-bg p-3">
      <div className="flex flex-col gap-1">
        <h2 className="text-md font-semibold text-text-strong">{t("studio.subtitles.pending.title")}</h2>
        <p className="text-sm text-text-body">{t("studio.subtitles.pending.body")}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" disabled={disabled || videoBusy || editorDirty} onClick={() => void use()}>
          {t("studio.subtitles.pending.use")}
        </Button>
        {pending.job_id && <Button type="button" variant="outline" size="sm" disabled={disabled}
          onClick={() => void keep(pending.job_id!)}>{t("studio.subtitles.pending.keep")}</Button>}
      </div>
      {editorDirty && <p className="text-sm text-text-body">{t("studio.subtitles.pending.saveFirst")}</p>}
    </section>}
    {!pending && source.active_extraction_id && <section aria-label={t("studio.subtitles.current.label")}
      className="flex items-start gap-2 rounded-lg border border-border bg-surface p-3">
      <Icons.success aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ok" />
      <div className="flex flex-col gap-1">
        <h2 className="text-md font-semibold text-text-strong">{t("studio.subtitles.current.title")}</h2>
        <p className="text-sm text-muted">{t("studio.subtitles.current.body")}</p>
      </div>
    </section>}
  </>;
}
