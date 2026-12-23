import { useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { isDirty } from "@/features/editor/model";
import { cancelJob } from "@/features/jobs/api";
import { activateExtraction } from "@/features/sources/api";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import type { PanelAction } from "./SubtitlesPanel";

/** A finished extraction waiting to replace the current subtitles (ExtractionSetupPage.tsx:130-171), or the note that
 *  the current subtitles are active. */
export function PendingExtraction({ action }: { action: PanelAction }) {
  const t = useT();
  const { api, projectId, sourceId, studio, editor } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  // Like the panel fieldset: nothing is requested while a save runs, a run action starts or the AI holds the video.
  const studioBlocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const editorSaving = useEditorState((e) => e.saving);
  // The new subtitles reach the studio by re-reading the editor, which keeps an unsaved draft rather than replace it:
  // activating then would leave the old lines on screen against a newer server. So unsaved edits are saved first.
  const editorDirty = useEditorState((e) => !!e.history && isDirty(e.history.present));
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  if (!detail) return null;
  const source = detail.source;
  const pending = detail.pending_extraction ?? null;
  const disabled = studioBlocked || editorSaving || action.busy;

  const resolve = (call: () => Promise<unknown>, activates: boolean) => action.run(async () => {
    setNotice(null); setError(null);
    try {
      await call();
      // The new subtitles replace the editor's (clean) draft: re-read them, as opening the editor after activation did.
      if (activates) editor.getState().refreshResources();
    } catch (e) {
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
        <Button type="button" size="sm" disabled={disabled || editorDirty} onClick={() => void resolve(() => activateExtraction(api, projectId, sourceId, pending.id, {
          expected_active_extraction_id: source.active_extraction_id ?? null, expected_editor_revision: source.editor_revision ?? 1, replace_edited: true,
        }), true)}>{t("studio.subtitles.pending.use")}</Button>
        {pending.job_id && <Button type="button" variant="outline" size="sm" disabled={disabled}
          onClick={() => void resolve(() => cancelJob(api, projectId, pending.job_id!), false)}>{t("studio.subtitles.pending.keep")}</Button>}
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
