import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { Navigate, Route, Routes, useNavigate } from "react-router";
import { VideoSetupRoute } from "@/features/sources/VideoSetupPage";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import type { SourceStartRequest, SourceWorkflowPut, WorkflowMode } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { renderApp } from "../../support/render-app";
import { renderWithApi } from "../../support/render-with-api";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";

const ROUTE = "/projects/p1/sources/s1/setup";
const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };
const GROUPS = ["Trích sub", "Dịch", "Giọng", "Hình ảnh & âm thanh"];

function modeApi(opts: { mode: WorkflowMode | null; effective: WorkflowMode; box?: typeof BOX | null; aiRun?: boolean; note?: string | null;
  setup?: "needs_setup" | "ready_to_start"; defaultMode?: WorkflowMode }, api: MockApi = createMockApi(), sid = "s1"): MockApi {
  const spec = { ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: opts.box ?? null };
  const editor = fixtureEditorState({ source_id: sid, project_id: "p1", editor_revision: 4, active_extraction_id: null, render_spec: spec });
  const detail = fx.sourceDetail({
    source: { id: sid },
    setup_status: opts.setup ?? "needs_setup", extraction_config: null, workflow_mode: opts.mode, effective_workflow_mode: opts.effective,
    workflow_note: opts.note ?? null,
    ai_run: opts.aiRun ? { id: "r1", mode: opts.effective, state: "waiting_review", step: "preview", detail: null, turn_count: 3, max_turns: 40 } : null,
  } as never);
  return api
    .on("GET", "/projects/p1", fx.project())
    .on("GET", `/sources/${sid}`, detail)
    .on("GET", `/sources/${sid}/editor`, editor)
    .on("GET", "/settings/workflow", { default_mode: opts.defaultMode ?? "manual", ai_connection_id: null, max_turns: 40, max_repairs: 5 })
    .on("PUT", `/sources/${sid}/workflow`, (b: unknown) => ({ mode: (b as SourceWorkflowPut).mode, effective_mode: opts.effective, note: (b as SourceWorkflowPut).note }));
}

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

describe("video setup by workflow mode", () => {
  it("ai_auto hides parameter groups and starts without setup", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null }).on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const app = renderApp({ route: ROUTE, api });
    const start = await screen.findByRole("button", { name: "Bắt đầu" });
    expect(screen.getByRole("radio", { name: "AI auto" })).toBeChecked();
    for (const group of GROUPS) expect(screen.queryByText(group)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Subtitle size (px)")).not.toBeInTheDocument();
    expect(screen.getByText("AI chưa chọn")).toBeInTheDocument();
    expect(start).toBeEnabled();
    await app.user.click(start);
    const call = api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/start")!;
    expect((call.body as SourceStartRequest).until).toBe("preview_rendered");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await screen.findByText(/Đã bắt đầu/);
  });

  it("switch to manual control sets ai_review", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, aiRun: true, note: "giọng nữ trẻ" });
    const app = renderApp({ route: ROUTE, api });
    const chosen = await screen.findByRole("region", { name: "Thông số AI đã chọn" });
    expect(within(chosen).queryByText("AI chưa chọn")).not.toBeInTheDocument();
    await app.user.click(within(chosen).getByRole("button", { name: "Chuyển sang tự chỉnh" }));
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")!;
    expect(put.body).toEqual({ mode: "ai_review", note: "giọng nữ trẻ" });
  });

  it("manual shows four groups in order", async () => {
    const app = renderApp({ route: ROUTE, api: modeApi({ mode: "manual", effective: "manual", box: BOX, setup: "ready_to_start" }) });
    await screen.findByRole("radio", { name: "Manual" });
    const titles = [...app.container.querySelectorAll("details.setup-group > summary")].map((s) => s.textContent);
    expect(titles).toEqual(GROUPS);
    expect(screen.queryByText("AI sẽ kiểm tra/sửa")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start pipeline" })).toBeEnabled();
  });

  it("ai_review marks Dịch and Giọng as checked by the AI", async () => {
    const app = renderApp({ route: ROUTE, api: modeApi({ mode: "ai_review", effective: "ai_review", box: BOX, setup: "ready_to_start" }) });
    await screen.findByRole("radio", { name: "AI review" });
    const groups = [...app.container.querySelectorAll("details.setup-group")];
    const noted = groups.filter((g) => within(g as HTMLElement).queryByText("AI sẽ kiểm tra/sửa")).map((g) => g.querySelector("summary")!.textContent);
    expect(noted).toEqual(["Dịch", "Giọng"]);
  });

  it("names the Settings default when the video does not override it", async () => {
    const api = modeApi({ mode: null, effective: "ai_auto", defaultMode: "ai_auto" });
    renderApp({ route: ROUTE, api });
    expect(await screen.findByText("Theo mặc định (AI auto)")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "AI auto" })).toBeChecked();
  });

  it("saves an edited AI note before Start", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: "cũ" }).on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const app = renderApp({ route: ROUTE, api });
    const note = await screen.findByLabelText("Ghi chú cho AI");
    await app.user.clear(note);
    await app.user.type(note, "giọng nữ trẻ");
    await app.user.click(screen.getByRole("button", { name: "Bắt đầu" }));
    await screen.findByText(/Đã bắt đầu/);
    const put = api.calls.findIndex((c) => c.method === "PUT" && c.path === "/sources/s1/workflow");
    const start = api.calls.findIndex((c) => c.method === "POST" && c.path === "/sources/s1/start");
    expect(put).toBeGreaterThanOrEqual(0);
    expect(put).toBeLessThan(start);
    expect(api.calls[put].body).toEqual({ mode: "ai_auto", note: "giọng nữ trẻ" });
  });

  it("Dùng mặc định clears the video's own mode and keeps the note", async () => {
    const api = modeApi({ mode: "ai_review", effective: "ai_review", box: BOX, note: "giữ tên riêng", defaultMode: "manual" });
    const app = renderApp({ route: ROUTE, api });
    await app.user.click(await screen.findByRole("button", { name: "Dùng mặc định" }));
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")!;
    expect(put.body).toEqual({ mode: null, note: "giữ tên riêng" });
  });

  it("an unsaved AI note does not follow the user to another video", async () => {
    // I8: the route element is reused when only :sourceId changes.
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: null });
    modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: "ghi chú của video 2" }, api, "s2");
    useProjectStore.setState({ current: fx.project() } as never);
    function NextVideo() {
      const navigate = useNavigate();
      return <button type="button" onClick={() => void navigate("/projects/p1/sources/s2/setup")}>Video tiếp</button>;
    }
    const { user } = renderWithApi(<Routes>
      <Route path="/" element={<Navigate to={ROUTE} replace />} />
      <Route path="/projects/p1/sources/:sourceId/setup" element={<><NextVideo /><VideoSetupRoute /></>} />
    </Routes>, api);
    await user.type(await screen.findByLabelText("Ghi chú cho AI"), "chỉ cho video 1");
    await user.click(screen.getByRole("button", { name: "Video tiếp" }));
    await waitFor(() => expect(screen.getByLabelText("Ghi chú cho AI")).toHaveValue("ghi chú của video 2"));
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
  });
});
