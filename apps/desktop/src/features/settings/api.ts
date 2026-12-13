import type { ApiLike } from "@/lib/api/api-like";
import type { ModelInstallResponse, ModelState, ModelsResponse, ProviderSettingsResponse } from "@/lib/api/types";

// App-wide settings routes: no project header.
export function listModels(api: ApiLike): Promise<ModelState[]> {
  return api.get<ModelsResponse>("/models").then((r) => r.models);
}
export function installModel(api: ApiLike, modelId: string): Promise<ModelInstallResponse> {
  return api.post<ModelInstallResponse>(`/models/${encodeURIComponent(modelId)}/install`);
}
/** M4 route (GET /settings/providers); typed from the M4 plan until generated (TODO(M4) in pending-owner-types.ts). */
export function getProviderSettings(api: ApiLike): Promise<ProviderSettingsResponse> {
  return api.get<ProviderSettingsResponse>("/settings/providers");
}
