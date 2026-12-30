import type { SidecarConnection } from "../sidecar";
import { ApiError, type ErrorCode } from "./errors";

export const PROJECT_FOLDER_MISSING_EVENT = "frameflow:project-folder-missing";
export type HttpMethod = "GET" | "POST" | "PUT" | "DELETE";
export interface RequestOptions { projectId?: string; body?: unknown; signal?: AbortSignal }

function record(value: unknown): value is Record<string, unknown> { return typeof value === "object" && value !== null && !Array.isArray(value); }

export class ApiClient {
  readonly #base: URL;
  readonly #token: string;
  readonly #fetch: typeof fetch;
  constructor(conn: Pick<SidecarConnection, "base_url" | "token">, opts?: { fetchImpl?: typeof fetch }) {
    const base = new URL(conn.base_url);
    if (base.protocol !== "http:" || base.hostname !== "127.0.0.1" || base.username || base.password || base.search || base.hash || base.pathname !== "/") {
      throw new Error("The sidecar must use a loopback HTTP origin.");
    }
    this.#base = base;
    this.#token = conn.token;
    // Never store the bare global fetch: calling it as this.#fetch(...) makes the client its
    // receiver, and WebKit rejects that ("Can only call Window.fetch on instances of Window").
    this.#fetch = opts?.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  }
  async #send<T>(method: HttpMethod, path: string, opts: RequestOptions = {}, form?: FormData, asBlob = false): Promise<T> {
    if (!path.startsWith("/") || path.startsWith("//") || /[\\\r\n#]/.test(path)) throw new Error("Expected a sidecar API path.");
    const url = new URL(path, this.#base);
    if (url.origin !== this.#base.origin) throw new Error("Expected a sidecar API path.");
    const headers: Record<string, string> = { Authorization: `Bearer ${this.#token}`, Accept: "application/json" };
    if (opts.projectId) headers["X-FrameFlow-Project"] = opts.projectId;
    let body: BodyInit | undefined;
    if (form) body = form;
    else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
    let response: Response;
    try {
      response = await this.#fetch(url.toString(), { method, headers, body, signal: opts.signal, redirect: "error", credentials: "omit", cache: "no-store" });
    } catch (error) {
      if (opts.signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) throw error;
      throw new ApiError("The local engine could not be reached. Try restarting it.", { status: 0, code: "SIDECAR_UNREACHABLE", retryable: true });
    }
    if (response.status === 204) return undefined as T;
    if (asBlob && response.ok) return (await response.blob()) as T;
    let payload: unknown;
    try { payload = await response.json(); } catch { payload = null; }
    if (!response.ok) {
      const envelope = record(payload) ? payload : {};
      const fieldErrors: Record<string, string[]> = {};
      if (record(envelope.field_errors)) for (const [key, value] of Object.entries(envelope.field_errors)) {
        if (Array.isArray(value) && value.every((item) => typeof item === "string")) fieldErrors[key] = value;
      }
      const code = (typeof envelope.code === "string" ? envelope.code : "INTERNAL_ERROR") as ErrorCode;
      // A project folder can vanish while its pages are open; let the project route show its recovery state.
      if (code === "PROJECT_FOLDER_MISSING" && opts.projectId && typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent(PROJECT_FOLDER_MISSING_EVENT, { detail: { projectId: opts.projectId } }));
      }
      throw new ApiError(typeof envelope.message === "string" ? envelope.message : "The local engine returned an unexpected response.", {
        status: response.status,
        code,
        retryable: envelope.retryable === true,
        fieldErrors,
        diagnosticId: typeof envelope.diagnostic_id === "string" ? envelope.diagnostic_id : null,
        details: record(envelope.details) ? envelope.details : null,
      });
    }
    if (payload === null) throw new ApiError("The local engine returned an invalid JSON response.", { status: response.status, code: "INTERNAL_ERROR" });
    return payload as T;
  }
  request<T>(method: HttpMethod, path: string, opts?: RequestOptions): Promise<T> { return this.#send(method, path, opts); }
  get<T>(path: string, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.request("GET", path, opts); }
  post<T>(path: string, body?: unknown, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.request("POST", path, { ...opts, body }); }
  put<T>(path: string, body?: unknown, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.request("PUT", path, { ...opts, body }); }
  delete<T>(path: string, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.request("DELETE", path, opts); }
  postForm<T>(path: string, form: FormData, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.#send("POST", path, opts, form); }
  putForm<T>(path: string, form: FormData, opts?: Omit<RequestOptions, "body">): Promise<T> { return this.#send("PUT", path, opts, form); }
  getBlob(path: string, opts?: Omit<RequestOptions, "body">): Promise<Blob> { return this.#send<Blob>("GET", path, opts, undefined, true); }
}
