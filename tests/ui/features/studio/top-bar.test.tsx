import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { AppProviders } from "@/app/providers";
import { SidecarGate } from "@/app/SidecarGate";
import { AppRouter } from "@/app/routes";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { EditorState, PresetValue, SetupPut } from "@/lib/api/types";
import { createFakeEvents } from "../../support/fake-events";
import { createFakeNative } from "../../support/fake-native";
import { createFakeSidecar } from "../../support/fake-sidecar";
import type { MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";
import { renderStudio, studioApi, writes } from "./support";

beforeEach(() => {
  localStorage.clear();
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };
const boxed = (): Partial<EditorState> => ({ render_spec: { ...fixtureEditorState().render_spec, subtitle_box: BOX } });
const bar = async () => within(await screen.findByRole("toolbar", { name: "Video actions" }));
const posts = (api: MockApi, path: string) => api.calls.filter((c) => c.method === "POST" && c.path === path);
const typeTranslation = async (value: string) => fireEvent.change(await screen.findByLabelText("Translated text"), { target: { value } });
async function openMenu(user: UserEvent) {
  await user.click((await bar()).getByRole("button", { name: "More actions" }));
  return within(await screen.findByRole("menu"));
}
/** Opens the preset chip's popover and returns the queries over it. */
async function openChip(user: UserEvent, name: string | RegExp = "No preset") {
  await user.click(await screen.findByRole("button", { name }));
  return within(await screen.findByRole("dialog"));
}
/** The editor's voice track state, as the primary action reads it. */
const voiceTrack = (state: "missing" | "current"): Partial<EditorState> => {
  const { dependencies } = fixtureEditorState();
  return { dependencies: { ...dependencies, voice_track: { state, artifact_id: state === "current" ? "track" : null, engine_changed: false } } };
};

describe("primary action", () => {
  it("save: writes the drafts, and there is one Save button", async () => {
    const api = studioApi({ preview: "playable" }).on("PUT", "/sources/s1/editor", () => {
      const state = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 5, active_extraction_id: null });
      state.segments[0].translated_text = "Đổi";
      api.on("GET", "/sources/s1/editor", state);
      return { state, id_map: {} };
    });
    const { user } = renderStudio({ api, panel: "subtitles" });
    await typeTranslation("Đổi");
    const save = (await bar()).getByRole("button", { name: "Save" });
    expect(save).toHaveTextContent("Save");
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(writes(api).map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/editor"]));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
  });
  it("save: disabled while the drafts are invalid, and says why", async () => {
    // An OCR setup draft without a subtitle box cannot be saved.
    const { user } = renderStudio({ api: studioApi(), panel: "text" });
    fireEvent.change(await screen.findByLabelText("Subtitle size (px)"), { target: { value: "60" } });
    const save = await waitFor(async () => { const b = (await bar()).getByRole("button", { name: "Save" }); expect(b).toHaveTextContent("Save"); return b; });
    expect(save).toBeDisabled();
    await user.hover(save.parentElement!);
    expect((await screen.findAllByText(/Draw the subtitle box over the original subtitles/)).length).toBeGreaterThan(0);
  });
  it("resolveConflict: goes to the first conflict banner", async () => {
    const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 6 } });
    const { user } = renderStudio({ api, panel: "subtitles" });
    await typeTranslation("Đổi");
    await user.click((await bar()).getByRole("button", { name: "Save" }));
    await user.click(await (await bar()).findByRole("button", { name: "Resolve conflict" }));
    expect(screen.getByRole("dialog", { name: "Source changed" })).toHaveFocus();
  });
  it("progress: a download without a job shows progress and no action", async () => {
    renderStudio({ api: studioApi({ setupStatus: "downloading" }) });
    expect((await bar()).getByRole("progressbar", { name: /Download/ })).toBeVisible();
    expect((await bar()).queryByRole("button", { name: "Cancel processing" })).toBeNull();
  });
  it.each(["en", "vi"] as const)("progress: a step that is still initializing shows no percentage (%s)", async (locale) => {
    const job = fx.job({ id: "x1", kind: "extract", state: "running", step: "Reading on-screen text" });
    renderStudio({ api: studioApi({ setupStatus: "processing", detail: { current_job: job, jobs: [job] } }), locale });
    const live = (job_revision: number, step: string) => act(() => useSyncStore.getState().applyJobEvent(
      fx.event({ job_id: "x1", job_revision, project_id: "p1", batch_id: null, state: "running", step, progress: 0.4 })));
    await screen.findByRole("progressbar");
    live(5, "Reading on-screen text");
    expect(await screen.findByText(/40%/)).toBeVisible();
    live(6, "Initializing · Waiting for system resources");
    expect(screen.queryByText(/40%/)).toBeNull();
    expect(screen.getByRole("progressbar")).not.toHaveAttribute("value");
  });
  it("cancel: shows the running job's progress and cancels it", async () => {
    const job = fx.job({ id: "x1", kind: "extract", state: "running", step: "Reading on-screen text" });
    const api = studioApi({ setupStatus: "processing", detail: { current_job: job, jobs: [job] } })
      .on("POST", "/jobs/x1/cancel", fx.jobView({ id: "x1", kind: "extract", state: "cancelled", revision: 2 }));
    const { user } = renderStudio({ api });
    expect((await bar()).getByRole("progressbar", { name: "Extraction · Reading on-screen text" })).toBeVisible();
    // One line of text says what runs; it is not repeated beside the bar.
    expect((await bar()).getAllByText(/Extraction/)).toHaveLength(1);
    await user.click((await bar()).getByRole("button", { name: "Cancel processing" }));
    const dialog = within(screen.getByRole("alertdialog", { name: "Cancel processing?" }));
    await user.click(dialog.getByRole("button", { name: "Cancel processing" }));
    await waitFor(() => expect(posts(api, "/jobs/x1/cancel")).toHaveLength(1));
  });
  it("cancel: stays reachable next to Save while there are unsaved edits", async () => {
    const job = fx.job({ id: "x1", kind: "render", state: "running", step: "rendering" });
    renderStudio({ api: studioApi({ setupStatus: "review", preview: "playable", detail: { jobs: [job] } }), panel: "subtitles" });
    await typeTranslation("Đổi");
    expect((await bar()).getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect((await bar()).getByRole("button", { name: "Cancel processing" })).toBeEnabled();
  });
  it("cancel: re-reads the video when a job snapshot ends without an event", async () => {
    const job = fx.job({ id: "x1", kind: "tts", state: "running", step: "Generating voice · 12 / 67 segments" });
    const api = studioApi({ setupStatus: "review", detail: { current_job: job, jobs: [job] } });
    renderStudio({ api });
    expect((await bar()).getByRole("progressbar", { name: /12 \/ 67 segments/ })).toBeVisible();
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { id: "s1" }, setup_status: "review", extraction_config: null }));
    act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "x1", kind: "tts", revision: 5, state: "completed" })); });
    expect(await (await bar()).findByRole("button", { name: "Generate voice" })).toBeEnabled();
  });
  it("reviewSubtitles: opens the Subtitles panel", async () => {
    const api = studioApi({ setupStatus: "review", detail: { pending_extraction: { id: "e2", job_id: null } as never } });
    const { user, location } = renderStudio({ api, panel: "text" });
    await user.click((await bar()).getByRole("button", { name: "Review new subtitles" }));
    expect(location()).toBe("/projects/p1/sources/s1?panel=subtitles");
  });
  it("retry: retries the failed job and acknowledges an unknown provider outcome first", async () => {
    const api = studioApi({ setupStatus: "failed", detail: {
      review: { state: "needs_attention" as never, reasons: ["PROVIDER_OUTCOME_UNKNOWN"], job_id: "t1", job_kind: "translate", job_state: "failed", job_revision: 1 } } })
      .on("POST", "/jobs/t1/retry", fx.jobView({ id: "t1", kind: "translate", state: "queued", revision: 2 }));
    const { user } = renderStudio({ api });
    await user.click((await bar()).getByRole("button", { name: "Retry failed step" }));
    const dialog = within(screen.getByRole("dialog", { name: "Retry may charge again" }));
    await user.click(dialog.getByRole("checkbox"));
    await user.click(dialog.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(posts(api, "/jobs/t1/retry")[0]?.body).toEqual({ acknowledge_possible_charge: true }));
  });
  it("retry: a job waiting for review is a secondary Retry next to the primary action", async () => {
    const api = studioApi({ setupStatus: "review", detail: {
      review: { reasons: ["TTS_LOCAL_FAILED"], job_id: "v1", job_kind: "tts", job_state: "waiting_review", job_revision: 1 } } });
    renderStudio({ api });
    expect((await bar()).getByRole("button", { name: "Generate voice" })).toBeInTheDocument();
    expect((await bar()).getByRole("button", { name: "Retry failed step" })).toBeEnabled();
  });
  it("reviewAI: opens Review video", async () => {
    const api = studioApi({ setupStatus: "review", detail: { workflow_mode: "ai_review", effective_workflow_mode: "ai_review", workflow_status: "awaiting_approval" } });
    const { user, location } = renderStudio({ api });
    await user.click((await bar()).getByRole("button", { name: "Review AI result" }));
    expect(location()).toBe("/projects/p1/sources/s1?panel=review");
  });
  it("start: AI modes start at once, up to the preview", async () => {
    const api = studioApi({ setupStatus: "ready_to_start", editor: boxed(), detail: { workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } })
      .on("POST", "/sources/s1/start", { started: true, job_ids: ["j1"] });
    const { user } = renderStudio({ api });
    await user.click((await bar()).getByRole("button", { name: "Start processing" }));
    await waitFor(() => expect(posts(api, "/sources/s1/start")[0]?.body).toMatchObject({ until: "preview_rendered" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("start: disabled with the reasons in its tooltip", async () => {
    const { user } = renderStudio({ api: studioApi({ setupStatus: "ready_to_start" }) });     // OCR without a subtitle box
    const start = (await bar()).getByRole("button", { name: "Start processing" });
    expect(start).toBeDisabled();
    await user.hover(start.parentElement!);
    expect((await screen.findAllByText(/Draw the subtitle box over the original subtitles/)).length).toBeGreaterThan(0);
  });
  it("starts the saved setup and reports a revision conflict without losing the page", async () => {     // video-setup.test.tsx:337
    const api = studioApi({ setupStatus: "ready_to_start", editor: boxed() }).on("POST", "/sources/s1/start", { started: true, job_ids: ["j1", "j2"] });
    const { user } = renderStudio({ api });
    const start = async () => {
      await user.click((await bar()).getByRole("button", { name: "Start processing" }));
      const dialog = within(screen.getByRole("dialog", { name: "Choose how to run" }));
      await user.click(dialog.getByRole("radio", { name: /Continue automatically/ }));
      await user.click(dialog.getByRole("button", { name: "Start processing" }));
    };
    await start();
    await waitFor(() => expect(posts(api, "/sources/s1/start")).toHaveLength(1));
    expect(posts(api, "/sources/s1/start")[0].body)
      .toEqual({ expected_editor_revision: 4, expected_extraction_config_revision: null, until: "preview_rendered" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Choose how to run" })).toBeNull());

    api.fail("POST", "/sources/s1/start", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 6 } });
    await start();
    expect(await screen.findByText(/changed elsewhere/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Reload (discard my changes)" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Start processing" })).toBeNull();
    expect((await bar()).getByRole("button", { name: "Resolve conflict" })).toBeEnabled();
  });
  it("blocks save/start while busy or conflicted", async () => {                                         // video-setup.test.tsx:158
    const api = studioApi({ setupStatus: "ready_to_start", editor: boxed(), detail: { workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } });
    const pending = api.defer("POST", "/sources/s1/start");
    const { user } = renderStudio({ api });
    const start = (await bar()).getByRole("button", { name: "Start processing" });
    await user.click(start);
    await waitFor(() => expect(start).toBeDisabled());
    expect((await bar()).queryByRole("button", { name: "Save" })).toBeNull();
    await act(async () => { pending.reject(Object.assign(new Error("down"))); });
    await waitFor(() => expect(start).toBeEnabled());
  });
  it("generateVoice: queues the voice once and stays off until the job ends", async () => {
    const api = studioApi({ setupStatus: "review" }).on("POST", "/sources/s1/voice", { job_id: "v1", segment_ids: ["a", "b", "c"] });
    const { user } = renderStudio({ api });
    const generate = (await bar()).getByRole("button", { name: "Generate voice" });
    await user.click(generate);
    await waitFor(() => expect(posts(api, "/sources/s1/voice")[0]?.body).toMatchObject({ segment_ids: ["a", "b", "c"] }));
    await waitFor(() => expect(generate).toBeDisabled());
    // A voice job that stops for review unlocks it again (voice-progress.test.tsx:58).
    act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "v1", kind: "tts", revision: 5, state: "waiting_review" })); });
    await waitFor(() => expect(generate).toBeEnabled());
  });
  it("export: queues the full video", async () => {
    const api = studioApi({ setupStatus: "review", editor: voiceTrack("current") })
      .on("POST", "/sources/s1/render", { job_id: "r1", snapshot_id: "snap", job_revision: 1 });
    const { user } = renderStudio({ api });
    await user.click((await bar()).getByRole("button", { name: "Export full video" }));
    await waitFor(() => expect(posts(api, "/sources/s1/render")).toHaveLength(1));
  });
  it("openOutput: opens the video's output folder", async () => {
    const native = createFakeNative();
    const { user } = renderStudio({ api: studioApi({ setupStatus: "done" }), native });
    await user.click((await bar()).getByRole("button", { name: "Open output folder" }));
    expect(native.revealed).toEqual([["p1", "outputs/s1"]]);
  });
  it("none: a video that still needs setup has no primary action", async () => {
    renderStudio({ api: studioApi() });
    const names = (await bar()).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(names).toEqual(["Undo", "Redo", "Save", "More actions", "Export"]);
  });
  it("a note-only AI edit shows Unsaved, enables Save, keeps Start, and Save writes the note", async () => {
    const aiDetail = { setup_status: "ready_to_start", workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } as const;
    const api = studioApi({ setupStatus: "ready_to_start", editor: boxed(), detail: { ...aiDetail, workflow_note: null } });
    api.on("PUT", "/sources/s1/workflow", (b) => {
      api.on("GET", "/sources/s1", fx.sourceDetail({ ...aiDetail, workflow_note: "giữ tên riêng" }));
      return { mode: "ai_review", effective_mode: "ai_review", note: (b as { note: string }).note };
    });
    const { user } = renderStudio({ api, panel: "ai" });
    const save = await screen.findByRole("button", { name: "Save" });
    const note = await screen.findByRole("textbox", { name: "Note for the AI" });
    expect(screen.queryByText("Unsaved changes")).toBeNull();
    await user.type(note, "giữ tên riêng");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    expect(save).toBeEnabled();
    expect(screen.getByRole("button", { name: "Start processing" })).toBeEnabled();        // the primary action ignores the note
    await user.click(save);
    await waitFor(() => expect(screen.queryByText("Unsaved changes")).toBeNull());
    expect(writes(api).map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow"]);
    expect(writes(api)[0].body).toEqual({ mode: "ai_review", note: "giữ tên riêng" });
    expect(screen.getByRole("textbox", { name: "Note for the AI" })).toHaveValue("giữ tên riêng");
  });
});

describe("more menu and preset chip", () => {
  it("applies a preset over everything but the boxes and saves this setup as a preset", async () => {
    const preset = fx.preset({ id: "pr1", name: "Kênh A" });
    preset.extraction_defaults = { ...preset.extraction_defaults!, region: null };
    preset.render_spec_defaults = { ...preset.render_spec_defaults!, masks: [], watermarks: [], subtitle_box: null,
      subtitle_style: { ...fixtureEditorState().render_spec.subtitle_style!, font_size_px: 77 } };
    const api = studioApi({ editor: boxed() }).on("GET", "/models", { models: [fx.model()] }).on("GET", "/presets", [preset])
      .on("PUT", "/sources/s1/setup", (b) => {
        // The editor now shows the revision the setup PUT produced, as the engine would.
        api.on("GET", "/sources/s1/editor", fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 5, active_extraction_id: null, render_spec: (b as SetupPut).render_spec }));
        return { editor_revision: 5, render_spec: (b as SetupPut).render_spec, localization_settings: (b as SetupPut).localization_settings };
      })
      .on("PUT", "/sources/s1/extraction-config", (b) => ({ ...(b as object), revision: 1, source_hash: null, source_video_id: "s1", updated_at: "2026-12-11T08:00:00.000Z" }))
      .on("PUT", "/sources/s1/applied-preset", (b) => b)
      .on("POST", "/presets", (b) => ({ ...(b as PresetValue), id: "pr2", revision: 1, created_at: "", updated_at: "" }));
    const { user } = renderStudio({ api });
    await user.click((await openChip(user)).getByRole("button", { name: "Apply preset…" }));
    const apply = within(await screen.findByRole("dialog", { name: "Apply a preset" }));
    await user.selectOptions(await apply.findByRole("combobox", { name: "Preset" }), "Kênh A");
    await user.click(apply.getByRole("button", { name: "Apply preset" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    // Right after Apply the video still matches the preset in every group.
    expect(await screen.findByRole("button", { name: "Preset: Kênh A" })).toBeInTheDocument();

    await user.click((await openChip(user, /^Preset: Kênh A/)).getByRole("button", { name: "Save as preset…" }));
    const saveAs = within(await screen.findByRole("dialog", { name: "Save this setup as a preset" }));
    expect(saveAs.getByRole("button", { name: "Save as preset" })).toBeDisabled();
    await user.type(saveAs.getByRole("textbox", { name: "Preset name" }), "  Của tôi ");
    await user.click(saveAs.getByRole("button", { name: "Save as preset" }));
    await waitFor(() => expect(posts(api, "/presets")).toHaveLength(1));
    const value = posts(api, "/presets")[0].body as PresetValue;
    expect(value.name).toBe("Của tôi");
    expect(value.render_spec_defaults?.subtitle_style?.font_size_px).toBe(77);
    expect(value.extraction_defaults?.region).toEqual(BOX);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await user.click((await bar()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/setup")).toBe(true));
    const saved = api.calls.find((c) => c.path === "/sources/s1/setup")!.body as SetupPut;
    expect(saved.render_spec.subtitle_box).toEqual(BOX);
    expect(saved.render_spec.subtitle_style?.font_size_px).toBe(77);
    await waitFor(() => expect(api.calls.filter((c) => c.method !== "GET").map((c) => c.path).at(-1)).toBe("/sources/s1/applied-preset"));
    expect(api.calls.find((c) => c.path === "/sources/s1/applied-preset")!.body).toEqual({ preset_id: "pr1", preset_revision: 1 });
  });
  it("keeps the preset dialog open and shows the error when saving a preset fails", async () => {
    const api = studioApi().fail("POST", "/presets", { status: 500, code: "INTERNAL_ERROR", message: "Disk full" });
    const { user } = renderStudio({ api });
    await user.click((await openChip(user)).getByRole("button", { name: "Save as preset…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Save this setup as a preset" }));
    await user.type(dialog.getByRole("textbox", { name: "Preset name" }), "A");
    await user.click(dialog.getByRole("button", { name: "Save as preset" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Disk full");
  });
  it("opens the output folder", async () => {
    const native = createFakeNative();
    const { user } = renderStudio({ api: studioApi(), native });
    await user.click((await openMenu(user)).getByRole("menuitem", { name: "Open output folder" }));
    expect(native.revealed).toEqual([["p1", "outputs/s1"]]);
  });
  it("start new pipeline from ⋯ after review", async () => {
    const api = studioApi({ setupStatus: "review", editor: boxed() }).on("POST", "/sources/s1/start", { started: true, job_ids: ["j1"] });
    const { user } = renderStudio({ api });
    await user.click((await openMenu(user)).getByRole("menuitem", { name: "Start new pipeline" }));
    const dialog = await screen.findByRole("dialog", { name: "Choose how to run" });
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));   // the menu does not pull focus back
    await user.click(within(dialog).getByRole("button", { name: "Start processing" }));
    await waitFor(() => expect(posts(api, "/sources/s1/start")[0]?.body).toMatchObject({ until: "translated" }));
    await waitFor(async () => expect((await bar()).getByRole("button", { name: "More actions" })).toHaveFocus());
  });
  it("start new pipeline is off while a draft is unsaved, and says why", async () => {
    const { user } = renderStudio({ api: studioApi({ setupStatus: "review", editor: boxed(), preview: "playable" }), panel: "subtitles" });
    await typeTranslation("Đổi");
    const item = (await openMenu(user)).getByRole("menuitem", { name: "Start new pipeline" });
    expect(item).toHaveAttribute("aria-disabled", "true");
    expect(item).toHaveAccessibleDescription("Save your changes first.");
  });
  it("offers a new pipeline when Retry took the primary action of a ready video", async () => {
    const api = studioApi({ setupStatus: "ready_to_start", editor: boxed(), detail: { review: { job_id: "t1", job_kind: "translate", job_state: "cancelled" } } });
    const { user } = renderStudio({ api });
    expect((await openMenu(user)).getByRole("menuitem", { name: "Start new pipeline" })).not.toHaveAttribute("aria-disabled");
  });
  it("applying a preset is off while the AI holds the video", async () => {
    const { user } = renderStudio({ api: studioApi({ detail: { workflow_status: "ai_running" } }) });
    expect((await openChip(user)).getByRole("button", { name: "Apply preset…" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect((await openMenu(user)).getByRole("menuitem", { name: "Open output folder" })).not.toHaveAttribute("aria-disabled");
  });
  it("has no preset items: they live in the preset chip", async () => {
    const { user } = renderStudio({ api: studioApi() });
    const menu = await openMenu(user);
    expect(menu.queryByRole("menuitem", { name: /preset/i })).toBeNull();
    expect(menu.getByRole("menuitem", { name: "Open output folder" })).toBeInTheDocument();
  });
  it("hides and shows the subtitle list", async () => {
    const { user } = renderStudio({ api: studioApi() });
    expect(await screen.findByRole("grid", { name: "Subtitles" })).toBeInTheDocument();
    await user.click((await openMenu(user)).getByRole("menuitem", { name: "Hide subtitle list" }));
    expect(screen.queryByRole("grid", { name: "Subtitles" })).toBeNull();
    await user.click((await openMenu(user)).getByRole("menuitem", { name: "Show subtitle list" }));
    expect(screen.getByRole("grid", { name: "Subtitles" })).toBeInTheDocument();
  });
});

describe("studio lifecycle", () => {
  it("shows loading, then the error with a working retry", async () => {
    const api = studioApi();
    const detail = api.defer("GET", "/sources/s1");
    const { user } = renderStudio({ api });
    expect(await screen.findByText("Loading video…")).toBeInTheDocument();
    await act(async () => { detail.reject(new Error("engine down")); });
    expect(await screen.findByRole("alert")).toHaveTextContent("engine down");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("toolbar", { name: "Video actions" })).toBeInTheDocument();
  });
  it("Mod+S saves everything", async () => {
    const api = studioApi({ preview: "playable" }).on("PUT", "/sources/s1/editor", () => ({
      state: fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 5, active_extraction_id: null }), id_map: {} }));
    renderStudio({ api, panel: "subtitles" });
    await typeTranslation("Đổi");
    fireEvent.keyDown(document.body, { key: "s", metaKey: true });
    await waitFor(() => expect(writes(api).map((c) => c.path)).toEqual(["/sources/s1/editor"]));
  });
  it("stays usable under StrictMode, whose extra cleanup must not dispose the stores", async () => {
    localStorage.setItem("frameflow.model-onboarding.v1", "seen");
    const api = studioApi({ preview: "playable" });
    const events = createFakeEvents({ autoAuthenticate: true });
    render(<StrictMode>
      <AppProviders sidecar={createFakeSidecar({ state: "ready", port: 5000 })} createApi={() => api} connectEvents={events.connect} native={createFakeNative()} locale="en">
        <SidecarGate><AppRouter router="memory" initialEntries={["/projects/p1/sources/s1?panel=subtitles"]} onLocationChange={vi.fn()} /></SidecarGate>
      </AppProviders>
    </StrictMode>);
    await typeTranslation("Đổi");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { id: "s1", title: "Re-read" }, extraction_config: null }));
    act(() => { events.sockets.at(-1)!.emit({ source_video_id: "s1", event_type: "state_changed", state: "completed" }); });
    expect(await screen.findByText("Re-read")).toBeInTheDocument();
  });
});
