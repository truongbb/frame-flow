import { useResource } from "@/lib/use-resource";
import { useT } from "@/i18n";
import { Icons } from "@/components/app/icons";
import { NativeSelect } from "@/components/app/NativeSelect";
import { getWorkflowSettings } from "@/features/settings/api";
import { WORKFLOW_MODES, workflowModeLabel } from "@/features/settings/workflow-modes";
import type { WorkflowMode } from "@/lib/api/types";
import { useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

/** Quick choice of how this video is processed; the AI panel has the note, Start and the details. */
export function ModeSelect() {
  const t = useT();
  const { api, studio } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const busy = useStudioSelector((s, e) => s.saving || s.busy || !!s.video.busy || e.saving);
  const defaults = useResource(() => getWorkflowSettings(api).catch(() => null), [api]);
  if (!detail) return null;
  const followed = defaults.data?.default_mode ?? (detail.workflow_mode === null ? detail.effective_workflow_mode : null);
  return (
    <span className="inline-flex w-60 min-w-0 items-center gap-2">
      <Icons.ai aria-hidden="true" className="size-4 shrink-0 text-muted" />
      <NativeSelect aria-label={t("studio.ai.mode.title")} value={detail.workflow_mode ?? ""}
        disabled={busy || detail.source.source_status !== "downloaded" || detail.workflow_status === "ai_running"}
        onChange={(e) => void studio.getState().changeMode((e.target.value || null) as WorkflowMode | null)}>
        <option value="">{followed ? t("studio.ai.mode.followsDefault", { mode: workflowModeLabel(followed) }) : t("studio.ai.mode.useDefault")}</option>
        {WORKFLOW_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
      </NativeSelect>
    </span>
  );
}
