import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createFakeNative } from "../../support/fake-native";
import { renderStudio, studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

const LINK = "https://www.bilibili.com/video/BV1x?p=1";
const detail = {
  source_artifact_id: "sa1", thumbnail_artifact_id: "ta1", source_size_bytes: 5_242_880,
  source: { title: "Clip 1", source_ref: LINK, platform_source_id: "BV1x", source_path: "sources/s1/gen/original.mp4", duration_ms: 65_000, width: 1920, height: 1080, frame_rate: 29.97 },
};

async function openInfo(native = createFakeNative(), d: object = detail) {
  const view = renderStudio({ api: studioApi({ detail: d }), native });
  const trigger = await screen.findByRole("button", { name: "Video info" });
  await view.user.click(trigger);
  return { ...view, native, dialog: within(await screen.findByRole("dialog", { name: "Video info" })) };
}

describe("video info", () => {
  it("puts an info button at the end of the breadcrumb", async () => {
    renderStudio({ api: studioApi({ detail }) });
    const crumbs = within(await screen.findByRole("navigation", { name: "Breadcrumb" }));
    const trigger = await crumbs.findByRole("button", { name: "Video info" });
    expect(trigger.compareDocumentPosition(crumbs.getByText("Clip 1")) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it("shows the title, platform, original link, size, format and the source thumbnail", async () => {
    const { dialog } = await openInfo();
    expect(dialog.getByText("Clip 1")).toBeInTheDocument();
    expect(dialog.getByText("Bilibili")).toBeInTheDocument();
    expect(dialog.getByText(LINK)).toBeInTheDocument();
    expect(dialog.getByText("BV1x")).toBeInTheDocument();
    expect(dialog.getByText("5.0 MB")).toBeInTheDocument();
    expect(dialog.getByText("1:05")).toBeInTheDocument();
    expect(dialog.getByText("1920×1080")).toBeInTheDocument();
    expect(dialog.getByText("29.97 fps")).toBeInTheDocument();
    expect(dialog.getByText("original.mp4")).toBeInTheDocument();
    expect(await dialog.findByRole("img", { name: "Source thumbnail" })).toHaveAttribute("src", "asset://thumb-ta1");
  });

  it("opens the folder that holds the video", async () => {
    const { user, native, dialog } = await openInfo();
    await user.click(dialog.getByRole("button", { name: "Open video folder" }));
    expect(native.revealed).toEqual([["p1", "sources/s1/gen"]]);
  });

  it("opens the original link in the browser and copies it", async () => {
    const { user, native, dialog } = await openInfo();
    await user.click(dialog.getByRole("button", { name: "Open link" }));
    expect(native.opened).toEqual([LINK]);
    await user.click(dialog.getByRole("button", { name: "Copy link" }));
    expect(await navigator.clipboard.readText()).toBe(LINK);
  });

  it("shows dashes and disables the folder button before the video is downloaded", async () => {
    const { dialog } = await openInfo(createFakeNative(), {
      source_artifact_id: null, thumbnail_artifact_id: null, source_size_bytes: null,
      source: { source_path: null, width: null, height: null, frame_rate: null, platform_source_id: null },
    });
    expect(dialog.getByRole("button", { name: "Open video folder" })).toBeDisabled();
    expect(dialog.queryByRole("img", { name: "Source thumbnail" })).toBeNull();
    expect(dialog.getAllByText("—").length).toBeGreaterThanOrEqual(3);
  });

  it("offers no open-in-browser button for a local file path", async () => {
    const { dialog } = await openInfo(createFakeNative(), { source: { platform: "local", source_ref: "/Users/me/clip.mp4" } });
    expect(dialog.getByText("/Users/me/clip.mp4")).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Open link" })).toBeNull();
    expect(dialog.getByRole("button", { name: "Copy link" })).toBeInTheDocument();
  });

  it("tells the user when the folder cannot be opened", async () => {
    const native = createFakeNative({ revealInFolder: () => Promise.reject(new Error("x")) });
    const { user, dialog } = await openInfo(native);
    await user.click(dialog.getByRole("button", { name: "Open video folder" }));
    expect(await screen.findByText("Could not open the video folder.")).toBeInTheDocument();
  });
});
