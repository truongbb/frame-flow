import { useCallback, useEffect, useRef, useState } from "react";
import { translate } from "@/i18n";
import { ApiError } from "./api/errors";

export function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e;
  return new ApiError(e instanceof Error ? e.message : translate("common.unexpectedError"), { status: 0, code: "INTERNAL_ERROR" });
}

interface ResourceState<T> { data: T | undefined; error: ApiError | null; loading: boolean }
type ResourceUpdate<T> = T | ((previous: T | undefined) => T);
export interface Resource<T> extends ResourceState<T> { reload(): Promise<void>; reloadAndGet(): Promise<T | undefined>; setData(d: ResourceUpdate<T>): void }

/**
 * Loads data and ignores every result that is no longer current. An epoch is bumped before each load, on every deps
 * change and on unmount, and by setData; success, error and loading updates apply only for the current epoch.
 */
export function useResource<T>(load: () => Promise<T>, deps: unknown[]): Resource<T> {
  const [state, setState] = useState<ResourceState<T>>({ data: undefined, error: null, loading: true });
  const epoch = useRef(0);
  const mounted = useRef(false);
  const loadRef = useRef(load);
  useEffect(() => { loadRef.current = load; });
  const run = useCallback(async (): Promise<T | undefined> => {
    const mine = ++epoch.current;
    setState((s) => (s.loading ? s : { ...s, loading: true }));
    try {
      const data = await loadRef.current();
      if (mounted.current && mine === epoch.current) {
        setState({ data, error: null, loading: false });
        return data;
      }
    } catch (e) {
      if (mounted.current && mine === epoch.current) setState((s) => ({ ...s, error: toApiError(e), loading: false }));
      return undefined;
    }
  }, []);
  useEffect(() => {
    mounted.current = true;
    void run();
    return () => { epoch.current++; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => () => { mounted.current = false; epoch.current++; }, []);
  const setData = useCallback((data: ResourceUpdate<T>) => {
    epoch.current++;
    setState((s) => ({ data: typeof data === "function" ? (data as (prev: T | undefined) => T)(s.data) : data, error: null, loading: false }));
  }, []);
  const reload = useCallback(async () => { await run(); }, [run]);
  return { ...state, reload, reloadAndGet: run, setData };
}
