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

/** The default fixture voice is a plain provider; swap in a cloned-voice provider so the engine picker applies. */
function withCloneVoice(api: MockApi): MockApi {
  const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
    render_spec: { ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: BOX } });
  editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, provider: "vizip" } };
  return api.on("GET", "/sources/s1/editor", editor);
}

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

describe("video setup by workflow mode", () => {
  it("keeps engine selection usable without a status when the engine probe fails", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_auto", effective: "ai_auto" }))
      .fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" })
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const { user } = renderApp({ route: ROUTE, api });
    const select = await screen.findByLabelText("Voice engine", { selector: "select" });
    expect(select).toBeEnabled();
    expect(select).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByText("Ready")).not.toBeInTheDocument();
    expect(screen.queryByText("Not installed")).not.toBeInTheDocument();
    await user.selectOptions(select, "vieneu");
    await waitFor(() => expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine")?.body).toEqual({ voice_engine: "vieneu" }));
  });

  it("ai_auto hides parameter groups and starts without setup", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null }).on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const app = renderApp({ route: ROUTE, api });
    const start = await screen.findByRole("button", { name: "Bắt đầu" });
    expect(screen.getByRole("radio", { name: "AI auto" })).toBeChecked();
    for (const group of GROUPS) expect(screen.queryByText(group)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Subtitle size (px)")).not.toBeInTheDocument();
    expect(screen.getByText("The AI has not chosen anything yet")).toBeInTheDocument();
    expect(start).toBeEnabled();
    await app.user.click(start);
    const call = api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/start")!;
    expect((call.body as SourceStartRequest).until).toBe("preview_rendered");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await screen.findByText(/Đã bắt đầu/);
  });

  it("shows the engine picker in AI auto mode too", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_auto", effective: "ai_auto", box: null }))
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "f5", effective_voice_engine: "f5" });
    const app = renderApp({ route: ROUTE, api });
    const select = await screen.findByLabelText("Voice engine", { selector: "select" });
    await app.user.selectOptions(select, "F5");
    await waitFor(() => expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine")?.body).toEqual({ voice_engine: "f5" }));
  });

  it("lets AI auto save a reference beside the engine before starting, without manual setup", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto" });
    const editor = fixtureEditorState({ editor_revision: 4, active_extraction_id: null });
    editor.localization_settings = null;
    api.on("GET", "/sources/s1/editor", editor)
      .on("POST", "/sources/s1/voice-reference", () => {
        editor.editor_revision = 5;
        editor.localization_settings = { ...fixtureEditorState().localization_settings!, voice: {
          provider: "f5", model: "default", voice_id: "default", reference_artifact_id: "ref-1",
          reference_sha256: "a".repeat(64), reference_text: "Xin chào",
        } };
        api.on("GET", "/sources/s1/editor", editor);
        return { editor_revision: 5, localization_settings: editor.localization_settings };
      });
    const { user } = renderApp({ route: ROUTE, api });
    const start = await screen.findByRole("button", { name: "Bắt đầu" });
    expect(start).toBeDisabled();
    const voice = screen.getByRole("region", { name: "Voice engine" });
    await user.upload(within(voice).getByLabelText("Reference clip (3–15 s)"), new File(["wav"], "demo.wav", { type: "audio/wav" }));
    await user.type(within(voice).getByLabelText("What the clip says"), "Xin chào");
    await user.click(within(voice).getByRole("button", { name: "Lưu giọng mẫu" }));
    await waitFor(() => expect(start).toBeEnabled());
    expect(within(voice).getByText("“Xin chào”")).toBeInTheDocument();
    const call = api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/voice-reference")!;
    expect((call.body as FormData).get("expected_editor_revision")).toBe("4");
    expect((call.body as FormData).get("transcript")).toBe("Xin chào");
    expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/setup")).toBe(false);
  });

  it("keeps the video's reference visible when changing the AI auto engine", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_auto", effective: "ai_auto" }));
    const editor = fixtureEditorState({ editor_revision: 4, active_extraction_id: null });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice,
      provider: "f5", reference_artifact_id: "ref-1", reference_sha256: "a".repeat(64), reference_text: "Giọng Demo" } };
    api.on("GET", "/sources/s1/editor", editor)
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const { user } = renderApp({ route: ROUTE, api });
    await user.selectOptions(await screen.findByLabelText("Voice engine", { selector: "select" }), "vieneu");
    await waitFor(() => expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine")).toBe(true));
    expect(screen.getByText("“Giọng Demo”")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bắt đầu" })).toBeEnabled();
    expect(screen.getByLabelText("Replace with a new clip (3–15 s)")).toBeInTheDocument();
  });

  it("loads the chosen library audio and transcript before saving it for this video", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_auto", effective: "ai_auto" }));
    const preset = fx.preset({ id: "demo", name: "Demo", voice: { provider: "f5", model: "default", voice_id: "default", reference_asset_id: "asset-1" } });
    api.on("GET", "/presets", [preset])
      .on("GET", "/presets/demo/assets", [{ id: "asset-1", kind: "voice_reference", transcript: "Mẫu trong thư viện", needs_replacement: false }])
      .on("GET", "/presets/demo/assets/asset-1/content", new Blob(["wav"], { type: "audio/wav" }));
    const { user } = renderApp({ route: ROUTE, api });
    await user.selectOptions(await screen.findByLabelText("Chọn giọng từ thư viện"), "demo");
    await waitFor(() => expect(screen.getByLabelText("What the clip says")).toHaveValue("Mẫu trong thư viện"));
    expect(screen.getByLabelText("Chọn giọng từ thư viện")).toHaveValue("demo");
    expect(screen.getByLabelText("Nghe giọng mẫu mới")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu giọng mẫu" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Bắt đầu" })).toBeDisabled();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  });
  it("restores the selected library voice after reopening Setup", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_auto", effective: "ai_auto" }));
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1" });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice,
      provider: "f5", reference_artifact_id: "project-copy", reference_sha256: "a".repeat(64), reference_text: "Mẫu trong thư viện" } };
    api.on("GET", "/sources/s1/editor", editor)
      .on("GET", "/presets", [fx.preset({ id: "demo", name: "Demo", voice: { provider: "f5", model: "default", voice_id: "default", reference_asset_id: "asset-1" } })])
      .on("GET", "/presets/demo/assets", [{ id: "asset-1", kind: "voice_reference", sha256: "a".repeat(64), transcript: "Mẫu trong thư viện", needs_replacement: false }]);
    renderApp({ route: ROUTE, api });
    const select = await screen.findByLabelText("Chọn giọng từ thư viện");
    await waitFor(() => expect(select).toHaveValue("demo"));
  });
  it("shows the engine picker in AI review mode inside the Giọng group", async () => {
    const api = withCloneVoice(modeApi({ mode: "ai_review", effective: "ai_review", box: BOX }));
    renderApp({ route: ROUTE, api });
    const group = (await screen.findByText("Giọng")).closest("details")!;
    expect(within(group).getByLabelText("Voice engine", { selector: "select" })).toBeInTheDocument();
  });
  it("keeps the provider select for an Azure voice", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
      render_spec: { ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: BOX } });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, provider: "azure" } };
    const api = modeApi({ mode: null, effective: "manual", box: BOX }).on("GET", "/sources/s1/editor", editor);
    renderApp({ route: ROUTE, api });
    expect(await screen.findByLabelText("Voice provider")).toBeInTheDocument();
    expect(screen.queryByLabelText("Voice engine", { selector: "select" })).not.toBeInTheDocument();
  });
  it("Bắt đầu is off while the AI is running this video", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, setup: "ready_to_start" });
    const detail = fx.sourceDetail({ source: { id: "s1" }, setup_status: "failed", extraction_config: null, workflow_mode: "ai_auto",
      effective_workflow_mode: "ai_auto", workflow_note: null, workflow_status: "ai_running",
      ai_run: { id: "r1", mode: "ai_auto", state: "waiting_job", step: "voice", detail: null, turn_count: 3, max_turns: 40 } } as never);
    api.on("GET", "/sources/s1", detail);
    renderApp({ route: ROUTE, api });
    expect(await screen.findByRole("button", { name: "Bắt đầu" })).toBeDisabled();
    expect(screen.getByText(/AI đang chạy video này/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Xem tiến độ ở Editor" })).toHaveAttribute("href", "/projects/p1/sources/s1/editor");
  });

  it("switch to manual control sets ai_review", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, aiRun: true, note: "giọng nữ trẻ" });
    const app = renderApp({ route: ROUTE, api });
    const chosen = await screen.findByRole("region", { name: "AI-chosen settings" });
    expect(within(chosen).queryByText("The AI has not chosen anything yet")).not.toBeInTheDocument();
    await app.user.click(within(chosen).getByRole("button", { name: "Switch to manual control" }));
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
    expect(await screen.findByText("Follows the default (AI auto)")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "AI auto" })).toBeChecked();
  });

  it("saves an edited AI note before Start", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: "cũ" }).on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const app = renderApp({ route: ROUTE, api });
    const note = await screen.findByLabelText("Note for the AI");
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
    await app.user.click(await screen.findByRole("button", { name: "Use the default" }));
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
    await user.type(await screen.findByLabelText("Note for the AI"), "chỉ cho video 1");
    await user.click(screen.getByRole("button", { name: "Video tiếp" }));
    await waitFor(() => expect(screen.getByLabelText("Note for the AI")).toHaveValue("ghi chú của video 2"));
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
  });
});
