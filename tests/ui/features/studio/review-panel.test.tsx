import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useSyncStore } from "@/features/jobs/sync-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useConnectionStore } from "@/lib/connection-store";
import type { PreviewManifest, SourceDetail } from "@/lib/api/types";
import { fx, type DeepPartial } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";
import { renderStudio, studioApi } from "./support";

const resetStores = () => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); };
beforeEach(resetStores);

const run = (state: string) => ({ id: "run-1", mode: "ai_auto", state, step: "tool", detail: "", turn_count: 3, max_turns: 40 }) as SourceDetail["ai_run"];
const video = (status: SourceDetail["workflow_status"], state: string | null, mode: "ai_auto" | "manual" = "ai_auto") => studioApi({
  setupStatus: "review", preview: "playable",
  detail: { workflow_mode: mode, effective_workflow_mode: mode, workflow_status: status, ai_run: state ? run(state) : null } as DeepPartial<SourceDetail>,
});
const rail = async () => within(await screen.findByRole("toolbar", { name: "Studio panels" }));
const blinks = (el: HTMLElement) => el.className.includes("motion-safe:animate-pulse");

describe("Review video in the rail", () => {
  it("shows under AI and blinks while the AI result waits, until it is open", async () => {
    const { user } = renderStudio({ api: video("awaiting_approval", "completed"), panel: "audio" });
    const bar = await rail();
    const names = bar.getAllByRole("button").map((b) => b.getAttribute("aria-label"));
    expect(names.slice(-3)).toEqual(["AI", "Review video", "Logs"]);
    const review = bar.getByRole("button", { name: "Review video" });
    expect(blinks(review)).toBe(true);
    expect(review).toHaveAttribute("aria-description", "The AI is done: watch the preview, then render the final video");
    expect(blinks(bar.getByRole("button", { name: "AI" }))).toBe(false);
    await user.click(review);
    expect(await screen.findByRole("region", { name: "Review AI result" })).toBeVisible();
    expect(blinks(review)).toBe(false);
    expect(screen.queryByRole("button", { name: "Review AI result" })).toBeNull();   // the top bar no longer points here
  });

  it("blinks AI while the AI runs, with nothing to review yet", async () => {
    renderStudio({ api: video("ai_running", "running"), panel: "audio" });
    const bar = await rail();
    const ai = bar.getByRole("button", { name: "AI" });
    expect(blinks(ai)).toBe(true);
    expect(ai).toHaveAttribute("aria-description", "The AI is working on this video");
    expect(bar.queryByRole("button", { name: "Review video" })).toBeNull();
  });

  it("stays, without blinking, once the final video is rendered", async () => {
    const { user } = renderStudio({ api: video("none", "completed"), panel: "audio" });
    const review = (await rail()).getByRole("button", { name: "Review video" });
    expect(blinks(review)).toBe(false);
    await user.click(review);
    expect(await screen.findByText("The final video is rendered.")).toBeVisible();
  });

  it.each([["none", null, "ai_auto"], ["ai_needs_you", "waiting_review", "ai_auto"], ["none", "completed", "manual"]] as const)(
    "is not there for %s / %s / %s", async (status, state, mode) => {
      const { location } = renderStudio({ api: video(status, state, mode), panel: "audio" });
      expect((await rail()).queryByRole("button", { name: "Review video" })).toBeNull();
      fireEvent.keyDown(document.body, { key: "7" });
      expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
    });
});

it("is not there when the only AI run came from the old manual AI tab", async () => {
  const api = studioApi({ setupStatus: "review", preview: "playable", detail: {
    workflow_mode: "ai_auto", effective_workflow_mode: "ai_auto", workflow_status: "none", ai_run: { ...run("completed"), mode: "manual_tab" },
  } as DeepPartial<SourceDetail> });
  renderStudio({ api, panel: "audio" });
  expect((await rail()).queryByRole("button", { name: "Review video" })).toBeNull();
});

describe("the Review video screen", () => {
  it("takes the whole screen, and the stage comes back afterwards", async () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const { location } = renderStudio({ api: video("awaiting_approval", "completed"), panel: "audio" });
    const stage = await screen.findByRole("button", { name: "Play" });
    pause.mockClear();
    fireEvent.keyDown(document.body, { key: "7" });
    await waitFor(() => expect(location()).toBe("/projects/p1/sources/s1?panel=review"));
    expect(stage).not.toBeVisible();
    expect(pause).toHaveBeenCalled();
    // Space must not start the video that is out of sight.
    fireEvent.keyDown(document.body, { key: " ", code: "Space" });
    expect(play).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "4" });
    await waitFor(() => expect(stage).toBeVisible());
    pause.mockRestore(); play.mockRestore();
  });

  it("keeps the note for the AI while the user looks at another panel", async () => {
    const { user } = renderStudio({ api: video("awaiting_approval", "completed"), panel: "review" });
    await user.type(await screen.findByLabelText("Note for the AI"), "Line 3 is rushed");
    const bar = await rail();
    await user.click(bar.getByRole("button", { name: "Subtitles" }));
    expect(screen.queryByLabelText("Note for the AI")).toBeNull();
    await user.click(bar.getByRole("button", { name: "Review video" }));
    expect(await screen.findByLabelText("Note for the AI")).toHaveValue("Line 3 is rushed");
  });

  it("stays reachable next to Save over unsaved edits, and renders only once they are saved", async () => {
    const api = video("awaiting_approval", "completed");
    const detail = await api.get<SourceDetail>("/sources/s1");
    const preview = await api.get<PreviewManifest>("/sources/s1/preview");
    const rendered = (state: "current" | "stale", revision: number) => ({ ...preview, editor_revision: revision, dependencies: { ...preview.dependencies,
      voice_track: { ...preview.dependencies.voice_track, state: "current" },
      preview_render: { ...preview.dependencies.preview_render, state, artifact_id: "pv1", editor_revision: 4 } } });
    api.on("GET", "/sources/s1/preview", rendered("current", 4));
    api.on("PUT", "/sources/s1/editor", () => {
      const state = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 5, active_extraction_id: null });
      state.segments[0].translated_text = "Đổi";
      api.on("GET", "/sources/s1/editor", state);
      api.on("GET", "/sources/s1/preview", rendered("stale", 5));
      api.on("GET", "/sources/s1", { ...detail, source: { ...detail.source, editor_revision: 5 } });
      return { state, id_map: {} };
    });
    const { user } = renderStudio({ api, panel: "subtitles" });
    fireEvent.change(await screen.findByLabelText("Translated text"), { target: { value: "Đổi" } });
    const top = within(await screen.findByRole("toolbar", { name: "Video actions" }));
    expect(top.getByRole("button", { name: "Save" })).toBeEnabled();
    await user.click(top.getByRole("button", { name: "Review AI result" }));
    const render = await screen.findByRole("button", { name: "Render final" });
    expect(await screen.findByText("Save your changes first, so the final video includes them.")).toBeVisible();
    expect(render).toBeDisabled();
    expect(screen.getByRole("button", { name: "Ask AI to keep fixing" })).toBeDisabled();
    await user.click(top.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/You edited the video after this preview/)).toBeVisible();
    await waitFor(() => expect(render).toBeEnabled());
    // The render uses the revision that was just saved, not the one this screen opened with.
    api.on("POST", "/sources/s1/render", { snapshot_id: "snap", job_id: "r1", job_revision: 1 });
    await user.click(render);
    await waitFor(() => expect(api.calls.find((call) => call.path === "/sources/s1/render")?.body).toMatchObject({ expected_editor_revision: 5 }));
  });

  it("asks for a new voice instead of offering a render the engine would refuse", async () => {
    const api = video("awaiting_approval", "completed");
    const preview = await api.get<PreviewManifest>("/sources/s1/preview");
    const withVoice = (state: "stale" | "current") => ({ ...preview, dependencies: { ...preview.dependencies,
      voice_track: { ...preview.dependencies.voice_track, state },
      preview_render: { ...preview.dependencies.preview_render, state: "stale", artifact_id: "pv1", editor_revision: 4 } } });
    api.on("GET", "/sources/s1/preview", withVoice("stale"));
    const { user, unmount } = renderStudio({ api, panel: "review" });
    expect(await screen.findByText("The voice does not match the current subtitles. Generate it again, then render.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Render final" })).toBeDisabled();
    const review = within(screen.getByRole("region", { name: "Review AI result" }));
    // A refused request says why here: the stage's messages are hidden on this screen.
    api.fail("POST", "/sources/s1/voice", { status: 409, code: "CUSTOM", message: "No reference voice" });
    await user.click(screen.getByRole("button", { name: "Generate voice" }));
    expect(await review.findByText(/No reference voice/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Ask AI to keep fixing" })).toBeEnabled();
    // While the voice is made, neither the render nor another AI run may start.
    api.on("POST", "/sources/s1/voice", { job_id: "jv", segment_ids: ["a"] });
    await user.click(screen.getByRole("button", { name: "Generate voice" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Ask AI to keep fixing" })).toBeDisabled());
    expect(review.queryByText(/No reference voice/)).toBeNull();
    const snapshot = (state: "running" | "failed", revision: number) => act(() => { useSyncStore.getState().applyJobSnapshot(
      fx.jobView({ id: "jv", kind: "tts", state, revision, ...(state === "failed" ? { error_code: "CUSTOM", error_detail: "Voice model missing" } : {}) })); });
    snapshot("running", 2);
    expect(screen.getByRole("button", { name: "Ask AI to keep fixing" })).toBeDisabled();
    snapshot("failed", 3);
    expect(await review.findByText(/Voice model missing/)).toBeVisible();
    await waitFor(() => expect(screen.getByRole("button", { name: "Ask AI to keep fixing" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Generate voice" })).toBeEnabled();
    // Nor may the voice be made while a request to the AI is on its way.
    api.defer("POST", "/sources/s1/ai-runs/continue");
    await user.type(review.getByRole("textbox"), "Slower");
    await user.click(screen.getByRole("button", { name: "Ask AI to keep fixing" }));
    await waitFor(() => expect(api.calls.some((call) => call.path === "/sources/s1/ai-runs/continue")).toBe(true));
    expect(screen.getByRole("button", { name: "Generate voice" })).toBeDisabled();
    unmount();
    resetStores();
    api.on("GET", "/sources/s1/preview", withVoice("current"));
    renderStudio({ api, panel: "review" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Render final" })).toBeEnabled());
    expect(screen.queryByRole("button", { name: "Generate voice" })).toBeNull();
  });

  it("leads to the line whose voice is too long, since making it again changes nothing", async () => {
    const api = video("awaiting_approval", "completed");
    const preview = await api.get<PreviewManifest>("/sources/s1/preview");
    const deps = { ...preview.dependencies, voice_track: { ...preview.dependencies.voice_track, state: "stale" as const }, voice_failed: ["c"] };
    api.on("GET", "/sources/s1/preview", { ...preview, dependencies: { ...deps, voice_missing: ["a"] } });
    const first = renderStudio({ api, panel: "review" });
    // Another line still needs its voice: making the voice comes first.
    expect(await screen.findByText(/The voice does not match the current subtitles/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Open this line" })).toBeNull();
    first.unmount();
    resetStores();
    api.on("GET", "/sources/s1/preview", { ...preview, dependencies: { ...deps, voice_missing: [] } });
    const { user, location } = renderStudio({ api, panel: "review" });
    expect(await screen.findByText(/The voice of 1 line is longer than the line \(.*2\.5/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Render final" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Open this line" }));
    expect(location()).toBe("/projects/p1/sources/s1?panel=subtitles");
  });

  it("says so when there is nothing to review", async () => {
    const { user, location } = renderStudio({ api: video("ai_running", "running"), panel: "review" });
    expect(await screen.findByText(/nothing to review yet/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Open AI" }));
    expect(location()).toBe("/projects/p1/sources/s1?panel=ai");
  });
});
