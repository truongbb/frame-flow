import { describe, expect, it } from "vitest";
import { createMockApi } from "./mock-api";
import { isApiError } from "@/lib/api/errors";
import { fx } from "./fixtures";

describe("mock api", () => {
  it("records calls with project id and rejects unmocked calls", async () => {
    const api = createMockApi().on("GET", "/jobs/j1", fx.jobView());
    await expect(api.get("/jobs/j1", { projectId: "p" })).resolves.toMatchObject({ id: "j1" });
    expect(api.calls[0]).toMatchObject({ method: "GET", path: "/jobs/j1", projectId: "p" });
    await expect(api.get("/x")).rejects.toThrow(/unmocked GET \/x/);
  });
  it("fail() rejects with an ApiError carrying the envelope", async () => {
    const api = createMockApi().fail("PUT", "/presets/pr1", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 4 } });
    const e = await api.put("/presets/pr1", {}).catch((x: unknown) => x);
    expect(isApiError(e, "REVISION_CONFLICT") && e.details?.current_revision === 4).toBe(true);
  });
  it("defer() resolves only when told", async () => {
    const api = createMockApi();
    const d = api.defer("GET", "/batches/b1");
    let settled = false;
    const p = api.get("/batches/b1").then((v) => { settled = true; return v; });
    await Promise.resolve(); await Promise.resolve();
    expect(settled).toBe(false);
    d.resolve({ ok: 1 });
    await expect(p).resolves.toEqual({ ok: 1 });
  });
});
