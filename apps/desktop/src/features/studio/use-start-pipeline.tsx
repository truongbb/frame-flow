import { useState } from "react";
import { useT, type MessageKey } from "@/i18n";
import { notify } from "@/lib/ui/notifications";
import { aiSetupBlocker, useAISetup } from "@/features/ai/use-ai-setup";
import { selectRunBusy, startReasons } from "./start-gate";
import { useStudioContext } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

export interface StartPipeline {
  /** Why it cannot start; empty when it can. */
  reasons: MessageKey[];
  disabled: boolean;
  /** Runs the AI at once; it stops at the preview. */
  begin(): void;
}

/** Starting the AI, for the primary action and "Start new pipeline". */
export function useStartPipeline(): StartPipeline {
  const { api, studio, editor } = useStudioContext();
  const t = useT();
  const [checking, setChecking] = useState(false);
  const busy = useStudioSelector(selectRunBusy);
  // Joined, so the selector returns a primitive.
  const joined = useStudioSelector((s, e) => startReasons(s, e).join("|"));
  const { blocker, reload } = useAISetup(api, true);
  const reasons = [...(joined ? joined.split("|") as MessageKey[] : []), ...(blocker ? [blocker] : [])];
  /** An AI start reads the setup again first: it may be unread, or changed since. */
  const startAI = async () => {
    if (checking) return;
    setChecking(true);
    try {
      const setup = await reload();
      if (!setup) notify(t("studio.ai.setup.unreadable"), "error");
      // The video can change meanwhile: check again.
      else if (!aiSetupBlocker(setup) && !startReasons(studio.getState(), editor.getState()).length) await studio.getState().startAI();
    } finally { setChecking(false); }
  };
  return {
    reasons, disabled: busy || checking || reasons.length > 0,
    begin: () => void startAI(),
  };
}
