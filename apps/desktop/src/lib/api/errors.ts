import type { components } from "./schema";

export type ErrorCode = components["schemas"]["ErrorCode"] | "SIDECAR_UNREACHABLE";
export interface ApiErrorOptions {
  status: number; code: ErrorCode; retryable?: boolean;
  fieldErrors?: Record<string, string[]>; diagnosticId?: string | null; details?: Record<string, unknown> | null;
}
export class ApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode;
  readonly retryable: boolean;
  readonly fieldErrors: Record<string, string[]>;
  readonly diagnosticId: string | null;
  readonly details: Record<string, unknown> | null;
  constructor(message: string, options: ApiErrorOptions) {
    super(message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code;
    this.retryable = options.retryable ?? false;
    this.fieldErrors = options.fieldErrors ?? {};
    this.diagnosticId = options.diagnosticId ?? null;
    this.details = options.details ?? null;
  }
}
export function isApiError(e: unknown, code?: ErrorCode): e is ApiError { return e instanceof ApiError && (code === undefined || e.code === code); }
export function isRevisionConflict(e: unknown): e is ApiError { return isApiError(e, "REVISION_CONFLICT"); }
