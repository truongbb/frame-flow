import { useState, type ReactNode } from "react";
import { translate, useT, type T } from "@/i18n";
import { errorMessage } from "@/i18n/engine";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError } from "@/lib/use-resource";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { changeAIRun } from "@/features/ai/ai-api";
import { attentionLabel } from "@/features/jobs/states";
import { CONFLICT_BANNER } from "./conflict-focus";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { usePrimaryAction } from "./use-primary-action";
import { useStudioSelector } from "./use-studio-spec";

const TONES = {
  info: "border-info-border bg-info-bg",
  warn: "border-warn-border bg-warn-bg",
  danger: "border-danger-border bg-danger-bg",
} as const;

/** One notice: its text on the left, its actions on the right. `conflict` names a conflict "Resolve conflict" can go to. */
function Banner({ tone, icon: Icon, role, conflict, children, actions }: {
  tone: keyof typeof TONES; icon: LucideIcon; role?: "status" | "alert"; conflict?: string; children: ReactNode; actions?: ReactNode;
}) {
  const conflictProps = conflict ? { role: "dialog", "aria-label": conflict, tabIndex: -1, [CONFLICT_BANNER]: "" } : { role };
  return (
    <div {...conflictProps} className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border px-3 py-2 text-sm text-text-body outline-none focus-visible:ring-2 focus-visible:ring-accent/40 ${TONES[tone]}`}>
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      <div className="min-w-0 flex-1 wrap-anywhere">{children}</div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

function BannerButton({ children, ...props }: { children: ReactNode; disabled?: boolean; onClick(): void }) {
  return <Button type="button" variant="outline" size="sm" {...props}>{children}</Button>;
}

function copy(text: string) {
  void (async () => {
    try { await navigator.clipboard.writeText(text); notify(translate("studio.banners.copied")); }
    catch { notify(translate("studio.banners.copyFailed"), "error"); }
  })();
}

/** Why a job stopped: the engine's reason, translated when known. */
const stopReason = (t: T, code: string) => errorMessage(t, code, attentionLabel(code));

/** The studio's notices above the stage, one per active state: the AI lock, conflicts, and what failed. */
export function StudioBanners() {
  const t = useT();
  const { api, projectId, studio, editor } = useStudioContext();
  const aiRunning = useStudio((s) => s.detail?.workflow_status === "ai_running");
  const aiRunId = useStudio((s) => s.detail?.ai_run?.id ?? null);
  const setupConflict = useStudio((s) => s.setup.conflict);
  const extractionConflict = useStudio((s) => s.extraction.conflict);
  const saveFailure = useStudio((s) => s.saveFailure);
  const error = useStudio((s) => s.error);
  const conflict = useEditorState((e) => e.conflict);
  const layoutConflict = useEditorState((e) => e.layoutConflict);
  const serverAhead = useEditorState((e) => e.serverAhead);
  const unsupportedStash = useEditorState((e) => e.unsupportedStash);
  const fieldErrors = useEditorState((e) => e.fieldErrors);
  // The stores ignore these actions while a save or a run action is in progress.
  const busy = useStudioSelector((s, e) => s.saving || s.busy || e.saving);
  const { retryJob } = usePrimaryAction();
  const [pausing, setPausing] = useState(false);
  const [pauseError, setPauseError] = useState<ApiError | null>(null);
  const [asking, setAsking] = useState<"conflict" | "stash" | null>(null);

  // A resolved conflict also ends the failed Save it caused.
  const clearFailure = () => studio.setState({ saveFailure: null });
  const reload = (part: "setup" | "extraction") => { clearFailure(); void studio.getState().reloadDiscarding(part); };
  const resolveLayout = (choice: "keep_mine" | "take_server") => { clearFailure(); editor.getState().resolveLayoutConflict(choice); };
  const discard = () => {
    clearFailure();
    if (asking === "stash") editor.getState().discardDraft();
    else void editor.getState().reloadDiscardingDraft();
  };
  const pauseAI = async () => {
    if (!aiRunId || pausing) return;
    setPausing(true); setPauseError(null);
    try {
      await changeAIRun(api, projectId, aiRunId, "cancel");
      editor.getState().refreshResources();
      await studio.getState().reloadDetail();
    } catch (e) { setPauseError(toApiError(e)); } finally { setPausing(false); }
  };

  return (
    <div data-slot="studio-banners" className="flex max-h-48 shrink-0 flex-col gap-2 overflow-y-auto border-b border-border p-2 empty:hidden">
      {aiRunning && <Banner tone="info" icon={Icons.ai} role="status"
        actions={<BannerButton disabled={pausing || !aiRunId} onClick={() => void pauseAI()}>{t("studio.ai.pause")}</BannerButton>}>
        <strong>{t("studio.banners.aiRunning")}</strong> <span>{t("studio.banners.aiLocked")}</span>
      </Banner>}
      <ErrorBanner error={pauseError} onDismiss={() => setPauseError(null)} />
      {setupConflict && <Banner tone="warn" icon={Icons.warning} conflict={t("studio.banners.setupConflictTitle")}
        actions={<BannerButton disabled={busy} onClick={() => reload("setup")}>{t("studio.banners.reloadDiscard")}</BannerButton>}>
        {t("studio.banners.setupConflict")}
      </Banner>}
      {extractionConflict !== null && <Banner tone="warn" icon={Icons.warning} conflict={t("studio.banners.extractionConflictTitle")}
        actions={<BannerButton disabled={busy} onClick={() => reload("extraction")}>{t("studio.banners.reload")}</BannerButton>}>
        {/* -1: the engine did not say which revision (studio-store.ts). */}
        {extractionConflict < 0 ? t("studio.banners.extractionConflictUnknown") : t("studio.banners.extractionConflict", { revision: extractionConflict })}
      </Banner>}
      {conflict && <Banner tone="warn" icon={Icons.warning} conflict={t("studio.banners.editorConflictTitle")} actions={<>
        <BannerButton disabled={busy} onClick={() => setAsking("conflict")}>{t("studio.banners.reloadLatest")}</BannerButton>
        <BannerButton onClick={() => copy(editor.getState().copyDraftText())}>{t("studio.banners.copyChanges")}</BannerButton>
      </>}>{t("studio.banners.editorConflict")}</Banner>}
      {layoutConflict && <Banner tone="warn" icon={Icons.warning} conflict={t("studio.banners.layoutConflictTitle")} actions={<>
        <BannerButton disabled={busy} onClick={() => resolveLayout("keep_mine")}>{t("studio.banners.keepLayout")}</BannerButton>
        <BannerButton disabled={busy} onClick={() => resolveLayout("take_server")}>{t("studio.banners.useNewLayout")}</BannerButton>
      </>}>{t("studio.banners.layoutConflict")}</Banner>}
      {serverAhead && <Banner tone="info" icon={Icons.info} role="status">{t("studio.banners.serverAhead")}</Banner>}
      {unsupportedStash && <Banner tone="warn" icon={Icons.warning} conflict={t("studio.banners.stashTitle")} actions={<>
        <BannerButton onClick={() => copy(unsupportedStash)}>{t("studio.banners.copyChanges")}</BannerButton>
        <BannerButton disabled={busy} onClick={() => setAsking("stash")}>{t("studio.banners.discardStash")}</BannerButton>
      </>}>{t("studio.banners.stash")}</Banner>}
      {saveFailure && <Banner tone="danger" icon={Icons.error} role="alert"
        actions={<BannerButton onClick={clearFailure}>{t("studio.banners.dismiss")}</BannerButton>}>
        {t("studio.save.stopped", { part: t(`studio.save.parts.${saveFailure.part}` as const), message: saveFailure.message })}
      </Banner>}
      {/* Field names and their messages are engine text, shown as received (EditorPage.tsx:234-238). */}
      {Object.entries(fieldErrors).map(([field, errors]) =>
        <Banner key={field} tone="danger" icon={Icons.error} role="alert">{`${field}: ${errors.join("; ")}`}</Banner>)}
      {/* A failed Start, mode or engine change: nothing else on the page shows it. */}
      <ErrorBanner error={error} onDismiss={() => studio.setState({ error: null })} />
      {retryJob && <Banner tone="info" icon={Icons.info} role="status">
        {retryJob.errorCode && <>{stopReason(t, retryJob.errorCode)} </>}{t("studio.banners.stepStopped")}
      </Banner>}
      {asking && <DiscardDialog kind={asking} onClose={() => setAsking(null)} onConfirm={discard} />}
    </div>
  );
}

/** Asks before a draft is dropped for good. */
function DiscardDialog({ kind, onClose, onConfirm }: { kind: "conflict" | "stash"; onClose(): void; onConfirm(): void }) {
  const t = useT();
  const stash = kind === "stash";
  return (
    <AlertDialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t(stash ? "studio.banners.discardStashTitle" : "studio.banners.discardTitle")}</AlertDialogTitle>
          <AlertDialogDescription>{t(stash ? "studio.banners.discardStashBody" : "studio.banners.discardBody")}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onConfirm}>{t(stash ? "common.discard" : "studio.banners.discardAndReload")}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
