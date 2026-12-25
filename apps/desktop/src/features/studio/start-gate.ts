// Why the pipeline cannot be started right now: shared by the top bar's Start, "Start new pipeline" and the AI panel.
import type { MessageKey } from "@/i18n";
import type { EditorStoreState } from "@/features/editor/store";
import { CLONE_PROVIDERS, setupErrors } from "@/features/sources/video-setup-model";
import { startBlockers, type StartBlocker } from "./primary-action";
import { selectConflict, selectDirty, type StudioState } from "./studio-store";

function currentSetupErrors(s: StudioState): MessageKey[] {
  const mode = s.extraction.form?.mode ?? s.setup.draft?.extraction_mode;
  return mode ? setupErrors({ render_spec: s.spec(), localization_settings: null, extraction_mode: mode }) : [];
}

/** startBlockers for the studio's current drafts. */
export function currentStartBlockers(s: StudioState): StartBlocker[] {
  const d = s.detail;
  if (!d) return ["notStartable"];
  const voice = s.localization()?.voice;
  const cloneVoice = !voice || CLONE_PROVIDERS.includes(voice.provider);
  return startBlockers({
    setupStatus: d.setup_status, workflowMode: d.effective_workflow_mode, aiRunning: d.workflow_status === "ai_running",
    aiPaused: d.workflow_status === "ai_needs_you",
    referenceMissing: cloneVoice && !voice?.reference_artifact_id, referencePending: s.reference.file !== null,
    setupErrorCount: currentSetupErrors(s).length,
  });
}

/** Everything that blocks Start, as messages; empty when it can start. The store does not refuse a Start over unsaved
 *  drafts, so this does. A run or save in progress is not a reason: see `selectRunBusy`. */
export function startReasons(s: StudioState, e: EditorStoreState): MessageKey[] {
  const reasons: MessageKey[] = [];
  if (selectConflict(s, e)) reasons.push("studio.primary.blockers.conflict");
  else if (selectDirty(s, e)) reasons.push("studio.primary.blockers.unsaved");
  if (s.detail && s.detail.source.source_status !== "downloaded") reasons.push("studio.primary.blockers.notDownloaded");
  const blockers = currentStartBlockers(s);
  for (const blocker of blockers) {
    if (blocker === "setupIncomplete") reasons.push(...currentSetupErrors(s));
    else if (blocker !== "notStartable") reasons.push(`studio.primary.blockers.${blocker}` as const);
  }
  // Only when nothing more precise explains it.
  if (!reasons.length && blockers.length) reasons.push("studio.primary.blockers.notStartable");
  return reasons;
}

/** The store drops run actions (Start, mode, engine) while any of these is in progress. */
export function selectRunBusy(s: StudioState, e: EditorStoreState): boolean {
  return s.saving || s.busy || !!s.video.busy || e.saving;
}

/** Why the AI run cannot start or resume over the editor draft; null when it can. */
export function draftBlock(s: StudioState, e: EditorStoreState): MessageKey | null {
  if (s.saving || e.saving) return "studio.ai.blockedSaving";
  if (selectConflict(s, e) || e.serverAhead) return "studio.ai.blockedConflict";
  if (selectDirty(s, e)) return "studio.ai.blockedUnsaved";
  return null;
}
