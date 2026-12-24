import { forwardRef, useImperativeHandle } from "react";
import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { useConnectionStore } from "@/lib/connection-store";
import { fixtureEditorState, fixturePlayablePreview } from "../editor/fixtures";
import { createFakeNative } from "../../support/fake-native";
import { openExport, renderStudio, studioApi } from "./support";

const player = vi.hoisted(() => ({ seek: vi.fn(), play: vi.fn(), pause: vi.fn(), toggle: vi.fn(), currentMs: () => 0 }));
vi.mock("@/features/editor/preview/VideoCanvas", () => ({
  VideoCanvas: forwardRef<VideoCanvasHandle>(function VideoCanvas(_, ref) {
    useImperativeHandle(ref, () => player);
    return <div data-testid="stage-video" />;
  }),
}));

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

async function openStudio(native = createFakeNative()) {
  const editor = fixtureEditorState({ source_id: "s1", project_id: "p1" });
  const preview = fixturePlayablePreview(editor);
  preview.dependencies.preview_render = { ...preview.dependencies.preview_render, artifact_id: "art", state: "current" };
  const { user } = renderStudio({
    api: studioApi({ setupStatus: "review" }).on("GET", "/sources/s1/editor", editor).on("GET", "/sources/s1/preview", preview),
    panel: "text", native,
  });
  await screen.findByTestId("stage-video");
  const open = async () => {
    await user.click((await openExport(user)).getByRole("menuitem", { name: "Review video" }));
    return screen.findByRole("dialog", { name: "Rendered preview" });
  };
  return { user, open };
}

it("pauses the stage, so two soundtracks never play together", async () => {
  const { open } = await openStudio();
  expect(player.pause).not.toHaveBeenCalled();
  await open();
  expect(player.pause).toHaveBeenCalled();
});

it("keeps the studio's shortcuts off while a dialog has the keyboard", async () => {
  const { open } = await openStudio();
  fireEvent.keyDown(document.body, { key: " ", code: "Space" });
  expect(player.toggle).toHaveBeenCalledTimes(1);   // the shortcut works outside the dialog
  const video = await within(await open()).findByTestId("rendered-preview");
  // Not prevented: the video keeps its own Space behaviour.
  expect(fireEvent.keyDown(video, { key: " ", code: "Space" })).toBe(true);
  expect(player.toggle).toHaveBeenCalledTimes(1);
});

it("says the preview is out of date when the draft has unsaved edits", async () => {
  const { user, open } = await openStudio();
  const dialog = await open();
  expect(within(dialog).getByText(/exact result of your current settings/)).toBeVisible();
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await user.click(screen.getByRole("button", { name: "Approve all" }));
  expect(await screen.findByText("Unsaved changes")).toBeVisible();
  expect(within(await open()).getByText(/Rendered before your latest changes/)).toBeVisible();
});

it("says when the preview cannot be loaded, and tries again", async () => {
  const native = createFakeNative();
  const load = native.requestMediaUrl;
  let missing = true;
  native.requestMediaUrl = (project, artifact) => (missing && artifact === "art" ? Promise.reject(new Error("gone")) : load(project, artifact));
  const { user, open } = await openStudio(native);
  const dialog = await open();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Could not load the rendered preview.");
  expect(within(dialog).queryByText("Loading…")).toBeNull();
  missing = false;
  await user.click(within(dialog).getByRole("button", { name: "Retry" }));
  expect(await within(dialog).findByTestId("rendered-preview")).toHaveAttribute("src", "asset://thumb-art");
  // The file can also fail in the player itself.
  fireEvent.error(within(dialog).getByTestId("rendered-preview"));
  expect(await within(dialog).findByRole("alert")).toBeVisible();
});
