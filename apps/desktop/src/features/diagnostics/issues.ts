import type { MessageKey, T } from "@/i18n";
import type { components } from "@/lib/api/schema";
type Issue = components["schemas"]["DiagnosticIssue"];
export type DiagnosticCode = components["schemas"]["DiagnosticCode"];
const SEVERITY_RANK: Record<Issue["severity"], number> = { error: 0, warning: 1, info: 2 };
/** An unknown engine severity ranks after info. */
const severityRank = (severity: string): number =>
  Object.hasOwn(SEVERITY_RANK, severity) ? SEVERITY_RANK[severity as Issue["severity"]] : Object.keys(SEVERITY_RANK).length;
/** Errors first, then warnings, info and any severity the app does not know; ties keep the engine's order. */
export function sortIssues(issues: Issue[]): Issue[] {
  return [...issues].sort((a, b) => severityRank(a.severity) - severityRank(b.severity));
}

/**
 * The translated fix for each engine diagnostic code. A `Record` over the generated union, so a new
 * engine code without an entry, or an entry for a code the engine does not send, fails typecheck.
 */
export const ISSUE_ACTION_KEYS: Record<DiagnosticCode, MessageKey> = {
  FFMPEG_MISSING: "diagnostics.issueAction.FFMPEG_MISSING",
  FFPROBE_MISSING: "diagnostics.issueAction.FFPROBE_MISSING",
  FFMPEG_INTEGRITY_FAILED: "diagnostics.issueAction.FFMPEG_INTEGRITY_FAILED",
  YTDLP_MISSING: "diagnostics.issueAction.YTDLP_MISSING",
  BACKEND_UNAVAILABLE: "diagnostics.issueAction.BACKEND_UNAVAILABLE",
  NO_MODELS_INSTALLED: "diagnostics.issueAction.NO_MODELS_INSTALLED",
  MODELS_DIR_UNWRITABLE: "diagnostics.issueAction.MODELS_DIR_UNWRITABLE",
  DISK_SPACE_LOW: "diagnostics.issueAction.DISK_SPACE_LOW",
  ENCODER_UNAVAILABLE: "diagnostics.issueAction.ENCODER_UNAVAILABLE",
  CPU_ENCODER_FALLBACK: "diagnostics.issueAction.CPU_ENCODER_FALLBACK",
  CUDA_UNAVAILABLE: "diagnostics.issueAction.CUDA_UNAVAILABLE",
  CREDENTIALS_DIR_NOT_PRIVATE: "diagnostics.issueAction.CREDENTIALS_DIR_NOT_PRIVATE",
  RUNTIME_NOT_UTF8: "diagnostics.issueAction.RUNTIME_NOT_UTF8",
  LOCAL_PROVIDER_UNAVAILABLE: "diagnostics.issueAction.LOCAL_PROVIDER_UNAVAILABLE",
};

export function isDiagnosticCode(code: string): code is DiagnosticCode {
  return Object.hasOwn(ISSUE_ACTION_KEYS, code);
}

/** The translated fix for a known code; an unknown code keeps the engine's action as received. */
export function issueAction(t: T, code: string, fallback: string): string {
  return isDiagnosticCode(code) ? t(ISSUE_ACTION_KEYS[code]) : fallback;
}

/**
 * Engine text that the translated summary and action cannot carry: for a local provider, which
 * provider, what is wrong with it and the adapter's own hint. `null` for every other code, whose
 * engine action is a fixed string the catalogue already translates.
 */
export function issueDetail(issue: Issue): string | null {
  return issue.code === "LOCAL_PROVIDER_UNAVAILABLE" ? `${issue.summary} ${issue.action}` : null;
}
