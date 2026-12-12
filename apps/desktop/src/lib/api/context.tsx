import { useConnectionStore } from "../connection-store";
import type { ApiLike } from "./api-like";

/** The API client of the current sidecar connection. Throws when no connection has been established yet. */
export function useApi(): ApiLike {
  const api = useConnectionStore((s) => s.api);
  if (!api) throw new Error("The local engine is not connected yet.");
  return api;
}
/** The connection generation; include it in resource deps so data reloads after a sidecar restart. */
export function useGeneration(): number { return useConnectionStore((s) => s.generation); }
