import { useEffect } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { getAutoMode, type AutoModeStatus } from "./auto-mode-api";

const listeners = new Map<ApiLike, Set<(status: AutoModeStatus) => void>>();

/** A saved response updates the settings summary and sidebar immediately, invalidating older polls. */
export function publishAutoMode(api: ApiLike, status: AutoModeStatus): void {
  listeners.get(api)?.forEach((listener) => listener(status));
}

export function useAutoMode(active = true) {
  const api = useApi();
  const generation = useGeneration();
  const resource = useResource(() => getAutoMode(api), [api, generation, active]);
  const { reload, setData } = resource;
  useEffect(() => {
    const subscriptions = listeners.get(api) ?? new Set();
    subscriptions.add(setData);
    listeners.set(api, subscriptions);
    return () => {
      subscriptions.delete(setData);
      if (subscriptions.size === 0) listeners.delete(api);
    };
  }, [api, setData]);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => { void reload(); }, 15_000);
    return () => clearInterval(timer);
  }, [active, reload]);
  return resource;
}
