import { translate, type MessageKey } from "@/i18n";
import type { SourcePhase } from "@/lib/api/types";

export type Tone = "neutral" | "accent" | "info" | "ok" | "warn" | "danger";

/** Where a video, or a batch as a whole, stands: in pipeline order. `completed` means the final video is rendered. */
export const PHASE_TONE: Record<SourcePhase, Tone> = {
  waiting: "neutral", downloading: "info", downloaded: "accent", extracting: "info", extracted: "accent",
  translating: "info", translated: "accent", voicing: "info", voiced: "accent", previewing: "info", previewed: "accent",
  ai_running: "info", awaiting_approval: "warn", needs_review: "warn", rendering: "info", completed: "ok", failed: "danger",
};
export const PHASES = Object.keys(PHASE_TONE) as SourcePhase[];
const PHASE_KEYS: ReadonlyMap<string, MessageKey> = new Map(
  PHASES.map((phase): [string, MessageKey] => [phase, `library.phase.${phase}`]),
);

export function phaseLabel(phase: string): string {
  const key = PHASE_KEYS.get(phase);
  return key ? translate(key) : phase.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}
export function phaseTone(phase: string): Tone {
  return PHASE_TONE[phase as SourcePhase] ?? "neutral";
}
