import { useConnectionStore } from "../connection-store";
import type { ApiLike } from "./api-like";

/**
 * Stands in for the client while the engine starts, so screens can render their layout and loading states.
 * Its calls stay pending: when the engine connects, `useApi()` returns the real client and the connection
 * generation changes, so resources (which list `api` or the generation in their deps) load again on the real
 * client. Nothing is sent twice. Actions cannot reach it because controls are disabled until the engine is ready.
 */
const never = <T,>(): Promise<T> => new Promise<T>(() => undefined);
export const pendingApi: ApiLike = {
  get: () => never(),
  post: () => never(),
  put: () => never(),
  delete: () => never(),
  postForm: () => never(),
  putForm: () => never(),
  getBlob: () => never(),
} as ApiLike;

/** The API client of the current sidecar connection, or `pendingApi` until the engine connects. */
export function useApi(): ApiLike {
  return useConnectionStore((s) => s.api) ?? pendingApi;
}
/** The connection generation; include it in resource deps so data reloads after a sidecar restart. */
export function useGeneration(): number { return useConnectionStore((s) => s.generation); }
