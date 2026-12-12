import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";

const conn = { base_url: "http://127.0.0.1:5000", token: "tok" };
const json = (body: unknown, status: number) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("ApiClient.putForm / getBlob", () => {
  it("putForm sends PUT multipart with bearer and project header and no JSON content-type", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{"status":"unverified"}', { status: 200, headers: { "content-type": "application/json" } }));
    const api = new ApiClient(conn, { fetchImpl });
    const form = new FormData(); form.append("file", new Blob(["# Netscape"]), "cookies.txt");
    await api.putForm("/settings/source-credentials/bilibili", form, { projectId: "p1" });
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("http://127.0.0.1:5000/settings/source-credentials/bilibili");
    expect(init.method).toBe("PUT");
    expect(init.body).toBe(form);
    expect(init.headers["Authorization"]).toBe("Bearer tok");
    expect(init.headers["X-FrameFlow-Project"]).toBe("p1");
    expect(init.headers["Content-Type"]).toBeUndefined();
  });
  it("putForm maps a 422 envelope to ApiError with field_errors", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(json({ code: "CREDENTIAL_INVALID", message: "Invalid cookies", field_errors: { file: ["not a cookies.txt file"] }, diagnostic_id: "d1" }, 422));
    const error = await new ApiClient(conn, { fetchImpl }).putForm("/settings/source-credentials/bilibili", new FormData()).catch((e: unknown) => e);
    expect(isApiError(error, "CREDENTIAL_INVALID")).toBe(true);
    expect(error).toMatchObject({ status: 422, fieldErrors: { file: ["not a cookies.txt file"] }, diagnosticId: "d1" });
  });
  it("getBlob returns the body as a Blob with bearer auth and maps a 404 envelope", async () => {
    const fetchImpl = vi.fn()
      .mockResolvedValueOnce(new Response(new Uint8Array([137, 80, 78, 71]), { status: 200, headers: { "content-type": "image/png" } }))
      .mockResolvedValueOnce(json({ code: "NOT_FOUND", message: "missing", field_errors: {}, diagnostic_id: "d2" }, 404));
    const api = new ApiClient(conn, { fetchImpl });
    const blob = await api.getBlob("/presets/pr1/assets/pa1/content");
    expect(blob.size).toBe(4);
    expect(blob.type).toBe("image/png");
    expect(fetchImpl.mock.calls[0][1].headers.Authorization).toBe("Bearer tok");
    expect(fetchImpl.mock.calls[0][1].method).toBe("GET");
    await expect(api.getBlob("/presets/pr1/assets/nope/content")).rejects.toMatchObject({ status: 404, code: "NOT_FOUND" });
  });
});
