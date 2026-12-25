import type { MessageKey, PluralKey, T } from "@/i18n";

const COUNTED: Record<string, PluralKey> = {
  voice_needs_repair: "studio.ai.pending.voice",
  audio_review_required: "studio.ai.pending.audio",
};

const LABELS: Record<string, MessageKey> = {
  source_review_required: "studio.ai.pending.source",
  translation_review_required: "studio.ai.pending.translation",
  translation_incomplete: "studio.ai.pending.translationMissing",
  speech_plan_required: "studio.ai.pending.speechPlan",
  preview_review_required: "studio.ai.pending.preview",
  final_review_required: "studio.ai.pending.final",
};

/** What a paused run still has to do, in the reader's words. Types without a label are left to the technical details. */
export function pendingChecks(t: T, pending: Record<string, number> | undefined): string[] {
  const has = (type: string) => (pending?.[type] ?? 0) > 0;
  return [
    ...Object.entries(COUNTED).filter(([type]) => has(type)).map(([type, key]) => t.plural(key, pending![type]!)),
    ...Object.entries(LABELS).filter(([type]) => has(type)).map(([, key]) => t(key)),
  ];
}

export function countIssues(issues: Array<Record<string, unknown>>): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const issue of issues) {
    const type = String(issue.type ?? issue.code ?? "other");
    counts[type] = (counts[type] ?? 0) + 1;
  }
  return counts;
}

/** How many problems the model itself reported, beyond checks that simply have not run yet. */
export function reportedProblems(pending: Record<string, number>): number {
  return Object.entries(pending).reduce((sum, [type, count]) => (type in LABELS || type in COUNTED ? sum : sum + count), 0);
}
