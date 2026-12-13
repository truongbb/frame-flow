import type { ApiLike } from "@/lib/api/api-like";
import type { HealthResponse, CapabilitiesResponse } from "@/lib/api/types";
import type { SidecarState } from "@/lib/sidecar";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
export type Section<T> =
  | { ok: true; value: T }
  | { ok: false; error: ApiError };
export interface DiagnosticsSnapshot {
  sidecar: SidecarState;
  health: Section<HealthResponse> | null;
  capabilities: Section<CapabilitiesResponse> | null;
}
export async function loadDiagnostics(
  api: ApiLike | null,
  sidecar: SidecarState,
): Promise<DiagnosticsSnapshot> {
  if (!api || sidecar.state !== "ready")
    return { sidecar, health: null, capabilities: null };
  const [h, c] = await Promise.allSettled([
    api.get<HealthResponse>("/health"),
    api.get<CapabilitiesResponse>("/capabilities"),
  ]);
  return {
    sidecar,
    health:
      h.status === "fulfilled"
        ? { ok: true, value: h.value }
        : { ok: false, error: toApiError(h.reason) },
    capabilities:
      c.status === "fulfilled"
        ? { ok: true, value: c.value }
        : { ok: false, error: toApiError(c.reason) },
  };
}
export function diagnosticsReportText(snapshot: DiagnosticsSnapshot): string {
  return JSON.stringify(
    snapshot,
    (key, value) => (key === "token" ? undefined : value),
    2,
  );
}
