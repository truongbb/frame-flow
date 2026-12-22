import type { ApiLike } from "@/lib/api/api-like";
import type {
  HealthResponse, JobAccepted, MlRuntimeVerifyResult, MlRuntimeView, ModelInstallResponse, ModelState, ModelsResponse, ProviderCredentialPut, ProviderCredentialState,
  ProviderSettingsPut, ProviderSettingsResponse, SourceCredentialView, ToolsState,
} from "@/lib/api/types";

const enc = encodeURIComponent;
export type CookiePlatform = SourceCredentialView["platform"];

// App-wide settings routes: no project header.
export function listModels(api: ApiLike): Promise<ModelState[]> {
  return api.get<ModelsResponse>("/models").then((r) => r.models);
}
export function installModel(api: ApiLike, modelId: string): Promise<ModelInstallResponse> {
  return api.post<ModelInstallResponse>(`/models/${enc(modelId)}/install`);
}

// Local processing libraries (ML runtime) installed after first launch.
export function getMlRuntime(api: ApiLike): Promise<MlRuntimeView> {
  return api.get<MlRuntimeView>("/runtime/ml");
}
export function installMlRuntime(api: ApiLike): Promise<MlRuntimeView> {
  return api.post<MlRuntimeView>("/runtime/ml/install");
}
export function verifyMlRuntime(api: ApiLike): Promise<MlRuntimeVerifyResult> {
  return api.post<MlRuntimeVerifyResult>("/runtime/ml/verify");
}
/** States in which the libraries must be (re)installed before local processing works. */
export const ML_RUNTIME_NEEDS_INSTALL: readonly MlRuntimeView["state"][] = ["missing", "mismatch", "damaged"];

// M4 provider settings. Stored keys are write-only: responses carry key_present, never the key.
export function getProviderSettings(api: ApiLike): Promise<ProviderSettingsResponse> {
  return api.get<ProviderSettingsResponse>("/settings/providers");
}
/** Full replacement: providers missing from `body` are removed together with their stored keys. */
export function putProviderSettings(api: ApiLike, body: ProviderSettingsPut): Promise<ProviderSettingsResponse> {
  return api.put<ProviderSettingsResponse>("/settings/providers", body);
}
export function putProviderKey(api: ApiLike, providerId: string, value: string): Promise<ProviderCredentialState> {
  const body: ProviderCredentialPut = { value };
  return api.put<ProviderCredentialState>(`/settings/providers/${enc(providerId)}/credential`, body);
}
export function deleteProviderKey(api: ApiLike, providerId: string): Promise<ProviderCredentialState> {
  return api.delete<ProviderCredentialState>(`/settings/providers/${enc(providerId)}/credential`);
}

// M2 source cookies and yt-dlp.
export function listSourceCredentials(api: ApiLike): Promise<SourceCredentialView[]> {
  return api.get<SourceCredentialView[]>("/settings/source-credentials");
}
/** Multipart PUT with the form field "file"; the response never contains cookie contents. */
export function importSourceCookies(api: ApiLike, platform: CookiePlatform, file: File): Promise<SourceCredentialView> {
  const form = new FormData();
  form.append("file", file);
  return api.putForm<SourceCredentialView>(`/settings/source-credentials/${enc(platform)}`, form);
}
export function deleteSourceCookies(api: ApiLike, platform: CookiePlatform): Promise<void> {
  return api.delete<void>(`/settings/source-credentials/${enc(platform)}`);
}
export function getTools(api: ApiLike): Promise<ToolsState> {
  return api.get<ToolsState>("/tools");
}
export function updateYtDlp(api: ApiLike): Promise<JobAccepted> {
  return api.post<JobAccepted>("/tools/yt-dlp/update");
}
export function rollbackYtDlp(api: ApiLike): Promise<ToolsState> {
  return api.post<ToolsState>("/tools/yt-dlp/rollback");
}
export function getHealth(api: ApiLike): Promise<HealthResponse> {
  return api.get<HealthResponse>("/health");
}
