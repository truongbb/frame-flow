import type { WorkflowMode } from "@/lib/api/types";
import { translate } from "@/i18n";

type WorkflowModeOption = { value: WorkflowMode; label: string; help: string };

/** `label` and `help` are getters, so every read returns the copy in the active language. */
function mode(value: WorkflowMode): WorkflowModeOption {
  return {
    value,
    get label() { return translate(`settings.workflow.modes.${value}.label`); },
    get help() { return translate(`settings.workflow.modes.${value}.help`); },
  };
}

/** Mode labels and one-line help, shared by Settings → Workflow and the per-video Setup page. */
export const WORKFLOW_MODES: WorkflowModeOption[] = [mode("manual"), mode("ai_review"), mode("ai_auto")];

export const workflowModeLabel = (mode: WorkflowMode): string => WORKFLOW_MODES.find((m) => m.value === mode)?.label ?? mode;
