import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { draftFromState, patchSegment, serializeDraft } from "@/features/editor/model";
import { draftStorageKey } from "@/features/editor/project-persistence";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { EditorSaveRequest } from "@/lib/api/types";
import { fx } from "../../support/fixtures";
import type { MockApi } from "../../support/mock-api";
import { aiRun, connection } from "../ai/fixtures";
import { fixtureEditorState, fixturePlayablePreview } from "../editor/fixtures";
import { openExport, renderStudio, studioApi } from "./support";

beforeEach(() => {
  localStorage.clear();
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

const MY_BOX = { x: 0.1, y: 0.1, width: 0.8, height: 0.1 };
const AI_BOX = { x: 0.05, y: 0.8, width: 0.9, height: 0.15 };
const RUNNING = { workflow_status: "ai_running",
  ai_run: { id: "run-1", state: "running", step: "x", turn_count: 1, max_turns: 40, detail: null } } as const;
const editorState = (over: Parameters<typeof fixtureEditorState>[0] = {}) =>
  fixtureEditorState({ project_id: "p1", source_id: "s1", active_extraction_id: null, ...over });
const save = () => screen.getByRole("button", { name: "Save" });
const savedBody = (api: MockApi) => api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/editor")?.body as EditorSaveRequest | undefined;
const changeText = async (value: string) => fireEvent.change(await screen.findByLabelText("Translated text"), { target: { value } });
/** A 409 on the editor PUT: the draft conflicts with revision 6. */
async function editorConflict(prepare: (api: MockApi) => MockApi = (a) => a, before?: (user: ReturnType<typeof renderStudio>["user"]) => Promise<void>) {
  const api = prepare(studioApi({ preview: "playable" })).fail("PUT", "/sources/s1/editor", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 6 } });
  const view = renderStudio({ api, panel: "subtitles" });
  await changeText("Của tôi");
  await before?.(view.user);
  await view.user.click(save());
  return { ...view, api, dialog: within(await screen.findByRole("dialog", { name: "Source changed" })) };
}

/** A mode that reads no box, so only the editor draft is saved. */
const EMBEDDED = { mode: "embedded", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: null, revision: 1 };

describe("layout conflict", () => {
  /** A dirty draft stashed before an AI run that changed only the layout (same editor revision). */
  function setup() {
    const before = editorState({ render_spec: { ...fixtureEditorState().render_spec, subtitle_box: MY_BOX } });
    localStorage.setItem(draftStorageKey("s1"), serializeDraft(patchSegment(draftFromState(before), "a", { translated_text: "MỘT (của tôi)" })));
    const server = editorState({ render_spec: { ...structuredClone(before.render_spec), subtitle_box: AI_BOX } });
    expect(server.editor_revision).toBe(before.editor_revision);
    const api = studioApi({ preview: "playable", editor: server, detail: { extraction_config: EMBEDDED as never } }).on("PUT", "/sources/s1/editor", { state: server, id_map: {} });
    return { ...renderStudio({ api }), api, before };
  }
  it("a restored stash flags the AI layout change and Save cannot overwrite it silently", async () => {
    const { user, api } = setup();
    const dialog = await screen.findByRole("dialog", { name: "Layout changed" });
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
    // Taking the server layout keeps the user's cue edit.
    await user.click(within(dialog).getByRole("button", { name: "Use the new layout" }));
    expect(screen.queryByRole("dialog", { name: "Layout changed" })).toBeNull();
    await user.click(save());
    await waitFor(() => expect(savedBody(api)).toBeDefined());
    expect(savedBody(api)!.render_spec?.subtitle_box).toEqual(AI_BOX);
    expect(JSON.stringify(savedBody(api))).toContain("MỘT (của tôi)");
  });
  it("keeping my layout is an explicit choice that then saves the draft layout", async () => {
    const { user, api, before } = setup();
    const dialog = await screen.findByRole("dialog", { name: "Layout changed" });
    await user.click(within(dialog).getByRole("button", { name: "Keep my layout" }));
    await user.click(save());
    await waitFor(() => expect(savedBody(api)).toBeDefined());
    expect(savedBody(api)!.render_spec?.subtitle_box).toEqual(before.render_spec.subtitle_box);
  });
});

describe("AI lock", () => {
  it("editor read-only while AI runs and pause cancels", async () => {
    const api = studioApi({ detail: { ...RUNNING, jobs: [] } }).on("POST", "/ai-runs/run-1/cancel", { ...aiRun({ state: "cancelled", }) });
    const { user } = renderStudio({ api, panel: "subtitles" });
    expect(await screen.findByText("AI is running")).toBeVisible();
    expect(save()).toBeDisabled();
    expect(screen.getByLabelText("Translated text")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Generate voice" })).toBeNull();
    const reads = api.calls.filter((c) => c.path === "/sources/s1").length;
    await user.click(screen.getByRole("button", { name: "Pause AI to edit" }));
    expect(api.calls.find((c) => c.path === "/ai-runs/run-1/cancel")).toMatchObject({ method: "POST", projectId: "p1" });
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/sources/s1").length).toBeGreaterThan(reads));
  });
  it("says what a paused run has left to check", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you", ai_run: { ...RUNNING.ai_run, state: "waiting_review", step: "review_required",
      error: "The AI run exhausted its repair limit.", pending: { audio_review_required: 1 } } };
    renderStudio({ api: studioApi({ detail: paused as never }) });
    const banner = (await screen.findByText("The AI used all of its repairs before finishing.")).closest<HTMLElement>("[role=alert]")!;
    expect(banner).toHaveTextContent("Still missing: the AI has not listened to 1 voice line.");
  });
  it("says the AI could not be reached and continues the same run", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you",
      ai_run: { ...RUNNING.ai_run, state: "waiting_review", step: "connection_failed", error: "Could not connect to the API endpoint" } };
    const api = studioApi({ detail: paused as never }).on("POST", "/ai-runs/run-1/resume", aiRun({ id: "run-1", state: "queued" }));
    const { user } = renderStudio({ api });
    const banner = (await screen.findByText("Could not connect to the AI service.")).closest<HTMLElement>("[role=alert]")!;
    expect(banner).toHaveTextContent("Check your network or switch to another one");
    await user.click(within(banner).getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(api.calls.some((c) => c.method === "POST" && c.path === "/ai-runs/run-1/resume")).toBe(true));
    // The network is still down: the retry is announced, and Start does not compete with Continue.
    expect(await screen.findByText("Tried again, and the AI stopped: Could not connect to the AI service.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Start/ })).toBeNull();
  });
  it("locks the studio once the AI continues, even when the video cannot be read again", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you",
      ai_run: { ...RUNNING.ai_run, state: "waiting_review", step: "connection_failed", error: "Could not connect to the API endpoint" } };
    const api = studioApi({ detail: paused as never }).on("POST", "/ai-runs/run-1/resume", aiRun({ id: "run-1", state: "queued" }));
    const { user } = renderStudio({ api });
    const button = await screen.findByRole("button", { name: "Continue" });
    // Start is not offered another way while the AI is paused.
    await user.click(screen.getByRole("button", { name: "More actions" }));
    expect(await screen.findByRole("menuitem", { name: /Start new pipeline/ })).toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{Escape}");
    api.fail("GET", "/sources/s1", { status: 500, code: "INTERNAL_ERROR" });
    await user.click(button);
    expect(await screen.findByText("AI is running")).toBeInTheDocument();
  });
  it("sends a rejected API key to the AI connections", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you",
      ai_run: { ...RUNNING.ai_run, state: "waiting_auth", step: "request", error: "API credential rejected" } };
    renderStudio({ api: studioApi({ detail: paused as never }) });
    const banner = (await screen.findByText("The AI service rejected the API key.")).closest<HTMLElement>("[role=alert]")!;
    expect(within(banner).getByRole("link", { name: "Open Settings" })).toHaveAttribute("href", "/settings?section=ai-connections");
    expect(within(banner).getByRole("button", { name: "Continue" })).toBeEnabled();
  });
  it("sends a run that is out of turns to the AI tab instead of continuing it", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you",
      ai_run: { ...RUNNING.ai_run, state: "waiting_review", step: "connection_failed", turn_count: 40, error: "Could not connect to the API endpoint" } };
    renderStudio({ api: studioApi({ detail: paused as never }) });
    const banner = (await screen.findByText("Could not connect to the AI service.")).closest<HTMLElement>("[role=alert]")!;
    expect(banner).toHaveTextContent("Raise the limit in the AI tab");
    expect(within(banner).queryByRole("button", { name: "Continue" })).toBeNull();
    expect(within(banner).getByRole("button", { name: "Open AI" })).toBeEnabled();
  });
  it("does not continue the AI over edits that are not saved", async () => {
    const paused = { ...RUNNING, workflow_status: "ai_needs_you",
      ai_run: { ...RUNNING.ai_run, state: "waiting_review", step: "connection_failed", error: "Could not connect to the API endpoint" } };
    renderStudio({ api: studioApi({ preview: "playable", detail: paused as never }), panel: "subtitles" });
    await changeText("Của tôi");
    expect(await screen.findByRole("button", { name: "Continue" })).toBeDisabled();
  });
  it("keeps showing why a run failed until it is dismissed", async () => {
    const failed = { ...RUNNING, workflow_status: "none",
      ai_run: { ...RUNNING.ai_run, state: "failed", step: "failed", error: "API request rejected (HTTP 400)" } };
    const { user } = renderStudio({ api: studioApi({ detail: failed as never }) });
    const banner = (await screen.findByText("The AI service rejected the request (HTTP 400).")).closest<HTMLElement>("[role=alert]")!;
    expect(within(banner).queryByRole("button", { name: "Continue" })).toBeNull();
    await user.click(within(banner).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("The AI service rejected the request (HTTP 400).")).toBeNull();
  });
  it("shows why the AI could not be paused", async () => {
    const api = studioApi({ detail: RUNNING }).fail("POST", "/ai-runs/run-1/cancel", { status: 500, code: "INTERNAL_ERROR", message: "Run is stuck" });
    const { user } = renderStudio({ api });
    await user.click(await screen.findByRole("button", { name: "Pause AI to edit" }));
    expect(await screen.findByText("Run is stuck", { selector: "[role=alert] *" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Pause AI to edit" })).toBeEnabled();
  });
  it("the AI panel stays usable while the other panels are locked", async () => {
    const api = studioApi({ detail: { ...RUNNING, jobs: [] } }).on("GET", AI_CONNECTIONS, { connections: [connection()] })
      .on("GET", "/sources/s1/ai-runs", { runs: [aiRun({ state: "running" })] });
    const { user } = renderStudio({ api, panel: "ai" });
    expect(await screen.findByRole("button", { name: "Cancel run" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Subtitles" }));
    expect(screen.getByLabelText("Translated text")).toBeDisabled();
  });
});

describe("conflicts and notices", () => {
  it("discarding an editor conflict asks through an AlertDialog", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const { user, api, dialog } = await editorConflict();
    await user.click(dialog.getByRole("button", { name: "Reload latest (discards my changes)" }));
    const ask = within(await screen.findByRole("alertdialog", { name: "Discard your changes?" }));
    await user.click(ask.getByRole("button", { name: "Cancel" }));
    expect(screen.getByLabelText("Translated text")).toHaveValue("Của tôi");
    api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 6 })).on("GET", "/sources/s1/preview", fixturePlayablePreview(editorState({ editor_revision: 6 })));
    await user.click(screen.getByRole("button", { name: "Reload latest (discards my changes)" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard and reload" }));
    expect(await screen.findByLabelText("Translated text")).toHaveValue("một");
    expect(screen.queryByRole("dialog", { name: "Source changed" })).toBeNull();
    expect(screen.queryByText(/Save stopped at/)).toBeNull();
    expect(confirm).not.toHaveBeenCalled();
  });
  it("discarding an editor conflict also drops the applied preset that Save has yet to record", async () => {
    // No capture settings and no boxes, so Save writes only the editor draft.
    const preset = { ...fx.preset({ id: "pr1", name: "Kênh A", revision: 2 }), extraction_defaults: null, render_spec_defaults: null };
    const { user, api, dialog } = await editorConflict((a) => a.on("GET", "/presets", [preset])
      // Applying copies the preset's watermarks and style into the project first; this preset has none.
      .on("POST", "/sources/s1/materialize-preset", { watermarks: [], subtitle_style: fixtureEditorState().render_spec.subtitle_style }), async (u) => {
      await u.click(await screen.findByRole("button", { name: "No preset" }));
      await u.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Apply preset…" }));
      const apply = within(await screen.findByRole("dialog", { name: "Apply a preset" }));
      await u.selectOptions(await apply.findByRole("combobox", { name: "Preset" }), "Kênh A");
      await u.click(apply.getByRole("button", { name: "Apply preset" }));
      expect(await screen.findByRole("button", { name: /^Preset: Kênh A/ })).toBeInTheDocument();
    });
    api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 6 })).on("GET", "/sources/s1/preview", fixturePlayablePreview(editorState({ editor_revision: 6 })));
    await user.click(dialog.getByRole("button", { name: "Reload latest (discards my changes)" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard and reload" }));
    expect(await screen.findByRole("button", { name: "No preset" })).toBeInTheDocument();
  });
  it("copies the draft of an editor conflict", async () => {
    const { user, dialog } = await editorConflict();
    const write = vi.spyOn(navigator.clipboard, "writeText");
    await user.click(dialog.getByRole("button", { name: "Copy my changes" }));
    expect(write).toHaveBeenCalledWith(expect.stringContaining("Của tôi"));
  });
  it("names the part a Save stopped at, and can be dismissed", async () => {
    const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 500, code: "SOMETHING_NEW" as never, message: "Disk full" });
    const { user } = renderStudio({ api, panel: "subtitles" });
    await changeText("Đổi");
    await user.click(save());
    const banner = await screen.findByText("Save stopped at subtitles and layout: Disk full");
    expect(banner).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Save stopped at/)).toBeNull();
  });
  it("a Save skipped because another action is writing shows no banner", async () => {
    const api = studioApi({ preview: "playable" });
    api.defer("POST", "/sources/s1/preview-render");
    const { user } = renderStudio({ api, panel: "subtitles" });
    await user.click((await openExport(user)).getByRole("menuitem", { name: "Render preview" }));
    fireEvent.keyDown(document.body, { key: "s", metaKey: true });
    expect(screen.queryByText(/Save stopped at|undefined/)).toBeNull();
  });
  it("shows a failed Start, which nothing else on the page reports", async () => {
    const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };
    const api = studioApi({ setupStatus: "ready_to_start", editor: { render_spec: { ...fixtureEditorState().render_spec, subtitle_box: BOX } },
      detail: {} })
      .fail("POST", "/sources/s1/start", { status: 422, code: "AI_CONNECTION_REQUIRED" as never, message: "Pick an AI connection first" });
    const { user } = renderStudio({ api });
    await user.click(await screen.findByRole("button", { name: "Start processing" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Pick an AI connection first");
    await user.click(within(alert).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Start processing" })).toBeEnabled();
  });
  it("a config conflict without a revision number does not invent one", async () => {
    const config = { mode: "asr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, asr_model_id: "asr-1", ocr_model_id: null, revision: 3 };
    const api = studioApi({ detail: { extraction_config: config as never } })
      .on("GET", "/models", { models: [fx.model({ model_id: "asr-1", area: "asr" })] })
      .fail("PUT", "/sources/s1/extraction-config", { status: 409, code: "REVISION_CONFLICT" });
    const { user } = renderStudio({ api, panel: "subtitles" });
    fireEvent.change(await screen.findByLabelText("Sample FPS"), { target: { value: "3" } });
    await user.click(save());
    expect(await screen.findByText("Settings changed elsewhere.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Text style" }));
    expect(screen.getByText("Settings changed elsewhere.")).toBeVisible();          // on every panel
    await user.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(screen.queryByText("Settings changed elsewhere.")).toBeNull());
  });
  it("an unreadable stash can be copied and discarded", async () => {
    localStorage.setItem(draftStorageKey("s1"), "{not json");
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "subtitles" });
    const banner = within(await screen.findByRole("dialog", { name: "Saved draft not restored" }));
    const write = vi.spyOn(navigator.clipboard, "writeText");
    await user.click(banner.getByRole("button", { name: "Copy my changes" }));
    expect(write).toHaveBeenCalledWith("{not json");
    await user.click(banner.getByRole("button", { name: "Discard the saved draft" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("dialog", { name: "Saved draft not restored" })).toBeNull();
    await changeText("Sửa được");
    expect(screen.getByLabelText("Translated text")).toHaveValue("Sửa được");
  });
  it("lists the editor's field errors", async () => {
    const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 422, code: "VALIDATION_FAILED", field_errors: { "segments.0.start_ms": ["Overlaps", "Too short"] } });
    const { user } = renderStudio({ api, panel: "subtitles" });
    await changeText("Đổi");
    await user.click(save());
    expect(await screen.findByText("segments.0.start_ms: Overlaps; Too short")).toBeVisible();
  });
  it("says why a step stopped, next to its Retry", async () => {
    const job = fx.job({ id: "v1", kind: "tts", state: "waiting_review", error_code: "TTS_LOCAL_FAILED" });
    renderStudio({ api: studioApi({ setupStatus: "review", detail: { current_job: job, jobs: [job],
      review: { reasons: ["TTS_LOCAL_FAILED"], job_id: "v1", job_kind: "tts", job_state: "waiting_review" } } }) });
    expect(await screen.findByText(/The local voice model failed\..*Retry it to keep the work already done, or start a new pipeline\./)).toBeVisible();
  });
  it("a revision moved in the background shows the server-ahead banner and keeps the draft", async () => {
    const older = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const paused = aiRun({ state: "waiting_review", step: "quality_gate", changes: [{ tool: "apply_segment_changes", applied_revision: 5 }] });
    const api = studioApi({ preview: "playable" })
      .on("GET", AI_CONNECTIONS, { connections: [connection()] })
      .on("GET", "/sources/s1/ai-runs", { runs: [paused] });
    const { user } = renderStudio({ api, panel: "subtitles" });
    fireEvent.change(await screen.findByLabelText("Source text"), { target: { value: "Local subtitle edit" } });
    api.on("GET", "/sources/s1/editor", { ...older, editor_revision: 5 }).on("GET", "/sources/s1/preview", fixturePlayablePreview({ ...older, editor_revision: 5 }));
    await user.click(screen.getByRole("button", { name: "AI" }));
    expect(await screen.findByText("This source changed in the background. Your edits are kept.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Subtitles" }));
    expect(screen.getByLabelText("Source text")).toHaveValue("Local subtitle edit");
  });
  it("speaks Vietnamese", async () => {
    renderStudio({ api: studioApi({ detail: RUNNING }), locale: "vi" });
    expect(await screen.findByText("AI đang chạy")).toBeVisible();
    await act(async () => undefined);
    expect(screen.getByRole("button", { name: "Tạm dừng AI để sửa" })).toBeEnabled();
  });
});
