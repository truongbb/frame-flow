import { ApiError, type ErrorCode } from "@/lib/api/errors";
import type { BatchStartResponse, ErrorEnvelope, IntakeItem } from "@/lib/api/types";

/** An error envelope plus its HTTP status, so an engine error is not mistaken for a client-side one (status 0). */
export type RouteErrorEnvelope = ErrorEnvelope & { status?: number };
/** Route state handed from intake to batch review (lost on reload; it describes a one-time import). */
export interface BatchRouteState { intakeItems?: IntakeItem[]; startResult?: BatchStartResponse; startError?: RouteErrorEnvelope }

export function toEnvelope(e: ApiError): RouteErrorEnvelope {
  return { code: e.code as ErrorEnvelope["code"], message: e.message, diagnostic_id: e.diagnosticId ?? "", field_errors: e.fieldErrors, details: e.details, retryable: e.retryable, status: e.status };
}
export function fromEnvelope(e: RouteErrorEnvelope): ApiError {
  return new ApiError(e.message, { status: e.status ?? 0, code: e.code as ErrorCode, diagnosticId: e.diagnostic_id || null, fieldErrors: e.field_errors as Record<string, string[]>, details: e.details ?? null });
}
