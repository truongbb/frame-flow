import { ApiError, type ErrorCode } from "@/lib/api/errors";
import type { HttpMethod, RequestOptions } from "@/lib/api/client";
import type { ApiLike } from "@/app/providers";

type Reply = unknown | ((body: unknown, opts?: RequestOptions) => unknown);
interface Failure { status: number; code: string; message?: string; field_errors?: Record<string, string[]>; details?: Record<string, unknown> }
interface Deferred { promise: Promise<unknown>; resolve(v: unknown): void; reject(e: unknown): void }
export interface MockCall { method: HttpMethod; path: string; body?: unknown; projectId?: string }
export interface MockApi extends ApiLike {
  on(method: HttpMethod, path: string, reply: (body: unknown, opts?: RequestOptions) => unknown): MockApi;
  on(method: HttpMethod, path: string, reply: Reply): MockApi;
  fail(method: HttpMethod, path: string, err: Failure): MockApi;
  defer(method: HttpMethod, path: string): { resolve(v: unknown): void; reject(e: unknown): void };
  calls: MockCall[];
}

export function apiError(err: Failure): ApiError {
  return new ApiError(err.message ?? err.code, {
    status: err.status, code: err.code as ErrorCode, fieldErrors: err.field_errors ?? {}, details: err.details ?? null, diagnosticId: "diag-test-1",
  });
}

export function createMockApi(): MockApi {
  const routes = new Map<string, { kind: "reply"; reply: Reply } | { kind: "fail"; err: Failure }>();
  const deferred = new Map<string, Deferred[]>();
  const calls: MockCall[] = [];
  function call(method: HttpMethod, path: string, body: unknown, opts?: RequestOptions): Promise<never> {
    calls.push({ method, path, body, projectId: opts?.projectId });
    const key = `${method} ${path}`;
    const queue = deferred.get(key);
    if (queue && queue.length > 0) return queue.shift()!.promise as Promise<never>;
    const route = routes.get(key);
    if (!route) return Promise.reject(new Error(`unmocked ${key}`));
    if (route.kind === "fail") return Promise.reject(apiError(route.err));
    try {
      const value = typeof route.reply === "function" ? (route.reply as (b: unknown, o?: RequestOptions) => unknown)(body, opts) : route.reply;
      return Promise.resolve(structuredClone(value)) as Promise<never>;
    } catch (e) { return Promise.reject(e); }
  }
  const api: MockApi = {
    calls,
    on(method, path, reply) { routes.set(`${method} ${path}`, { kind: "reply", reply }); return api; },
    fail(method, path, err) { routes.set(`${method} ${path}`, { kind: "fail", err }); return api; },
    defer(method, path) {
      let resolve!: (v: unknown) => void; let reject!: (e: unknown) => void;
      const promise = new Promise<unknown>((res, rej) => { resolve = res; reject = rej; });
      promise.catch(() => undefined);
      const key = `${method} ${path}`;
      deferred.set(key, [...(deferred.get(key) ?? []), { promise, resolve, reject }]);
      return { resolve, reject };
    },
    get: (path, opts) => call("GET", path, undefined, opts),
    post: (path, body, opts) => call("POST", path, body, opts),
    put: (path, body, opts) => call("PUT", path, body, opts),
    delete: (path, opts) => call("DELETE", path, undefined, opts),
    postForm: (path, form, opts) => call("POST", path, form, opts),
    putForm: (path, form, opts) => call("PUT", path, form, opts),
    getBlob: (path, opts) => call("GET", path, undefined, opts),
  };
  return api;
}
