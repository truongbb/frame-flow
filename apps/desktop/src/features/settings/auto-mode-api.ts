import type { ApiLike } from "@/lib/api/api-like";
import type { AutoModeSettings, AutoModeStatus } from "@/lib/api/types";
export type { AutoModeSettings, AutoModeStatus } from "@/lib/api/types";

function validStatus(value: AutoModeStatus): AutoModeStatus {
  if (!value || typeof value !== "object" || !value.settings || !value.counts || !Array.isArray(value.recent_actions) || !Array.isArray(value.items)) {
    throw new Error("Auto mode returned an invalid status response");
  }
  return value;
}

export function getAutoMode(api: ApiLike): Promise<AutoModeStatus> {
  return api.get<AutoModeStatus>("/auto-mode").then(validStatus);
}

export function putAutoMode(api: ApiLike, settings: AutoModeSettings): Promise<AutoModeStatus> {
  return api.put<AutoModeStatus>("/auto-mode", settings).then(validStatus);
}
