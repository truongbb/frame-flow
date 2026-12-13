import { ApiError, type ErrorCode } from "@/lib/api/errors";
import type { BatchStartResponse, ErrorEnvelope, IntakeItem } from "@/lib/api/types";

/** Route state handed from intake to batch review (lost on reload; it describes a one-time import). */
export interface BatchRouteState { intakeItems?: IntakeItem[]; startResult?: BatchStartResponse; startError?: ErrorEnvelope }

export function toEnvelope(e: ApiError): ErrorEnvelope {
  return { code: e.code as ErrorEnvelope["code"], message: e.message, diagnostic_id: e.diagnosticId ?? "", field_errors: e.fieldErrors, details: e.details, retryable: e.retryable };
}
export function fromEnvelope(e: ErrorEnvelope): ApiError {
  return new ApiError(e.message, { status: 0, code: e.code as ErrorCode, diagnosticId: e.diagnostic_id || null, fieldErrors: e.field_errors as Record<string, string[]>, details: e.details ?? null });
}
