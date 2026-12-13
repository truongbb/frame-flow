import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "@/lib/api/client";
import { isApiError, isRevisionConflict } from "@/lib/api/errors";

const conn = { base_url: "http://127.0.0.1:5000", token: "private-launch-token" };
function reply(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }); }
describe("authenticated API client", () => {
  it("sends the token only in authorization and preserves project and abort headers", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(reply({ id: "job" }));
    const signal = new AbortController().signal;
    await new ApiClient(conn, { fetchImpl }).get("/jobs/abc", { projectId: "p1", signal });
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("http://127.0.0.1:5000/jobs/abc");
    expect(String(url)).not.toContain(conn.token);
    expect(init).toMatchObject({ method: "GET", signal, redirect: "error", credentials: "omit", headers: { Authorization: `Bearer ${conn.token}`, "X-FrameFlow-Project": "p1" } });
  });
  it("preserves conflict details, validation fields, and diagnostic IDs", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(reply({ code: "REVISION_CONFLICT", message: "A newer revision exists.", retryable: false, field_errors: { "body.revision": ["stale"] }, diagnostic_id: "diag-1", details: { current_revision: 7 } }, 409));
    let error: unknown;
    try { await new ApiClient(conn, { fetchImpl }).put("/sources/s/editor", {}); } catch (e) { error = e; }
    expect(error).toMatchObject({ status: 409, code: "REVISION_CONFLICT", diagnosticId: "diag-1", fieldErrors: { "body.revision": ["stale"] }, details: { current_revision: 7 } });
    expect(isRevisionConflict(error)).toBe(true);
    expect(isApiError(error, "NOT_FOUND")).toBe(false);
  });
  it("maps a non-JSON 500 to a safe internal error", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response("private server trace", { status: 500 }));
    await expect(new ApiClient(conn, { fetchImpl }).get("/health")).rejects.toMatchObject({ status: 500, code: "INTERNAL_ERROR", retryable: false });
  });
  it("maps a network failure without exposing the token or native error", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockRejectedValue(new Error(`connection failed ${conn.token}`));
    const request = new ApiClient(conn, { fetchImpl }).get("/health");
    await expect(request).rejects.toMatchObject({ status: 0, code: "SIDECAR_UNREACHABLE", retryable: true });
    await expect(request).rejects.not.toThrow(conn.token);
  });
  it("keeps deliberate request cancellation distinct from an engine failure", async () => {
    const controller = new AbortController(); controller.abort();
    const error = new DOMException("cancelled", "AbortError");
    const fetchImpl = vi.fn<typeof fetch>().mockRejectedValue(error);
    await expect(new ApiClient(conn, { fetchImpl }).get("/health", { signal: controller.signal })).rejects.toBe(error);
  });
  it("does not send launch credentials to arbitrary URLs or redirects", async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const api = new ApiClient(conn, { fetchImpl });
    for (const path of ["https://example.com", "//example.com", "/\\example.com", "health"]) await expect(api.get(path)).rejects.toThrow("sidecar API path");
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(() => new ApiClient({ ...conn, base_url: "https://example.com" })).toThrow("loopback");
  });
  it("lets the browser add multipart boundaries and handles 204", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const form = new FormData(); form.append("watermark", new Blob(["synthetic"]), "mark.png");
    await expect(new ApiClient(conn, { fetchImpl }).postForm("/projects/p/assets", form, { projectId: "p" })).resolves.toBeUndefined();
    const init = fetchImpl.mock.calls[0][1];
    expect(init?.body).toBe(form);
    expect(init?.headers).not.toHaveProperty("Content-Type");
  });
});

describe("default fetch binding", () => {
  it("calls the global fetch with the window as receiver, as WebKit requires", async () => {
    // WebKit throws "Can only call Window.fetch on instances of Window" when fetch is invoked
    // as a method of another object; the release app hit this on every request.
    const strictFetch = vi.fn(function (this: unknown) {
      if (this !== globalThis && this !== undefined) throw new TypeError("Can only call Window.fetch on instances of Window");
      return Promise.resolve(reply([]));
    });
    vi.stubGlobal("fetch", strictFetch);
    try {
      await expect(new ApiClient(conn).get("/projects")).resolves.toEqual([]);
      expect(strictFetch).toHaveBeenCalledOnce();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
