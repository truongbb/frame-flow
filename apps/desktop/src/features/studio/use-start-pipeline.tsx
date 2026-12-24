import { useState, type ReactNode } from "react";
import type { MessageKey } from "@/i18n";
import { useAISetup } from "@/features/ai/use-ai-setup";
import { PipelineStartDialog, type PipelineUntil } from "@/features/sources/PipelineStartDialog";
import { selectRunBusy, startReasons } from "./start-gate";
import { useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

export interface StartPipeline {
  /** Why it cannot start; empty when it can. */
  reasons: MessageKey[];
  disabled: boolean;
  /** Manual mode asks how far to run; AI modes start at once and stop at the preview. */
  begin(): void;
  dialog: ReactNode;
}

/** Starting the pipeline, for the primary action and "Start new pipeline". */
export function useStartPipeline(): StartPipeline {
  const { api, studio, editor } = useStudioContext();
  const [open, setOpen] = useState(false);
  const busy = useStudioSelector(selectRunBusy);
  // Joined, so the selector returns a primitive.
  const joined = useStudioSelector((s, e) => startReasons(s, e).join("|"));
  const manual = useStudio((s) => s.detail?.effective_workflow_mode === "manual");
  const { blocker } = useAISetup(api, !manual);
  const reasons = [...(joined ? joined.split("|") as MessageKey[] : []), ...(blocker ? [blocker] : [])];
  const start = async (until: PipelineUntil) => {
    // The video can change while the dialog is open: check again.
    if (!startReasons(studio.getState(), editor.getState()).length) await studio.getState().startPipeline(until);
    setOpen(false);
  };
  return {
    reasons, disabled: busy || reasons.length > 0,
    begin: () => { if (manual) setOpen(true); else void start("preview_rendered"); },
    dialog: open ? <PipelineStartDialog pending={busy} onClose={() => setOpen(false)} onStart={(until) => void start(until)} /> : null,
  };
}
