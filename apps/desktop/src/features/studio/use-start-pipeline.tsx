import { useState } from "react";
import { useT, type MessageKey } from "@/i18n";
import { notify } from "@/lib/ui/notifications";
import { aiSetupBlocker, useAISetup } from "@/features/ai/use-ai-setup";
import type { EditorStoreState } from "@/features/editor/store";
import { selectRunBusy, startReasons } from "./start-gate";
import { useStudioContext } from "./StudioContext";
import type { RestartStep, StudioState } from "./studio-store";
import { useStudioSelector } from "./use-studio-spec";

export interface StartPipeline {
  /** Why it cannot start; empty when it can. */
  reasons: MessageKey[];
  disabled: boolean;
  /** Runs the AI at once; it stops at the preview. */
  begin(): void;
  /** Why a restart from `step` cannot run: as `reasons`, but unsaved drafts are no reason (they are saved first),
   *  and rendering the preview again needs no AI connection. */
  restartReasons(step: RestartStep): MessageKey[];
  restartDisabled(step: RestartStep): boolean;
  /** "Retry from step…": saves the drafts, then reruns from that step. */
  restartFrom(step: RestartStep): void;
}

const UNSAVED: MessageKey = "studio.primary.blockers.unsaved";
/** The reasons that stop a restart: Start's, without "unsaved". */
const restartBlockers = (s: StudioState, e: EditorStoreState): MessageKey[] => startReasons(s, e).filter((r) => r !== UNSAVED);

/** Starting the AI, for the primary action and "Retry from step…". */
export function useStartPipeline(): StartPipeline {
  const { api, studio, editor } = useStudioContext();
  const t = useT();
  const [checking, setChecking] = useState(false);
  const busy = useStudioSelector(selectRunBusy);
  // Joined, so the selector returns a primitive.
  const joined = useStudioSelector((s, e) => startReasons(s, e).join("|"));
  // The same without "unsaved": a restart saves the drafts itself.
  const restartJoined = useStudioSelector((s, e) => restartBlockers(s, e).join("|"));
  const { blocker, reload } = useAISetup(api, true);
  const reasons = [...(joined ? joined.split("|") as MessageKey[] : []), ...(blocker ? [blocker] : [])];
  const restartBase = restartJoined ? restartJoined.split("|") as MessageKey[] : [];
  /** An AI start reads the setup again first: it may be unread, or changed since. */
  const startAI = async (from?: RestartStep) => {
    if (checking) return;
    setChecking(true);
    try {
      // Rendering the preview again runs no AI, so it does not need the AI connection.
      const setup = from === "preview" ? null : await reload();
      if (from !== "preview" && !setup) notify(t("studio.ai.setup.unreadable"), "error");
      // The video can change meanwhile: check again.
      else if (from === "preview" || !aiSetupBlocker(setup!)) {
        const now = from ? restartBlockers(studio.getState(), editor.getState()) : startReasons(studio.getState(), editor.getState());
        if (!now.length) await studio.getState().startAI(from);
      }
    } finally { setChecking(false); }
  };
  return {
    reasons, disabled: busy || checking || reasons.length > 0,
    begin: () => void startAI(),
    restartReasons: (step) => [...restartBase, ...(blocker && step !== "preview" ? [blocker] : [])],
    restartDisabled: (step) => busy || checking || restartBase.length > 0 || (step !== "preview" && !!blocker),
    restartFrom: (step) => void startAI(step),
  };
}
