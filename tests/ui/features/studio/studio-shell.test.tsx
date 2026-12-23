import { beforeEach, describe, expect, it } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { paths } from "@/app/paths";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { fx } from "../../support/fixtures";
import { renderStudio, studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

describe("studio shell", () => {
  it("opens the studio at the source route in focus mode with the selected panel", async () => {
    const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
    expect(await screen.findByRole("button", { name: "Subtitles" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("complementary")).toBeNull();                         // P1 focus mode renders no <aside>
    await user.click(screen.getByRole("button", { name: "Audio & voice" }));
    expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
  });
  it("asks the engine gate for a fixed height, so a tall panel scrolls instead of stretching the stage off screen", async () => {
    // jsdom has no layout: this pins the two halves of the contract (SidecarGate.tsx and Studio.tsx).
    renderStudio({ api: studioApi(), panel: "regions" });
    await screen.findByRole("button", { name: "Subtitles" });
    const studio = document.querySelector("[data-fill-height]");
    expect(studio).toHaveClass("h-full", "min-h-0", "overflow-hidden");
    expect(studio?.parentElement?.tagName).toBe("FIELDSET");
    expect(studio?.parentElement).toHaveClass("has-[>[data-fill-height]]:h-full");
  });
  it("switches panels with 1–6 and keeps the editor draft", async () => {
    const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
    const field = await screen.findByLabelText("Translated text");
    fireEvent.change(field, { target: { value: "Bản nháp" } });
    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard("4");
    expect(screen.getByRole("button", { name: "Audio & voice" })).toHaveAttribute("aria-pressed", "true");
    expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
    await user.keyboard("3");
    expect(await screen.findByLabelText("Translated text")).toHaveValue("Bản nháp");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  });
  it("does not switch panels when 1–6 is typed in a text field", async () => {
    const { user } = renderStudio({ api: studioApi(), panel: "subtitles" });
    const field = await screen.findByLabelText("Translated text");
    await user.click(field);
    await user.keyboard("4");
    expect((field as HTMLTextAreaElement).value.endsWith("4")).toBe(true);
    expect(screen.getByRole("button", { name: "Subtitles" })).toHaveAttribute("aria-pressed", "true");
  });
  it("shows project, batch and video in one breadcrumb and goes back to the batch", async () => {
    const api = studioApi({ detail: { source: { batch_id: "b1", title: "Clip 1" } } })
      .on("GET", "/batches/b1", fx.batchView({ batch: { id: "b1", name: "Batch A" } }));
    const { user, location } = renderStudio({ api });
    const crumbs = within(await screen.findByRole("navigation", { name: "Breadcrumb" }));
    expect(await crumbs.findByText("Batch A")).toBeInTheDocument();
    expect(crumbs.getByText("Clip 1")).toBeInTheDocument();
    expect(crumbs.getByRole("link", { name: "Alpha" })).toBeInTheDocument();          // fx.project() name
    expect(screen.getAllByRole("link", { name: /Back to batch/ })).toHaveLength(1);
    await user.click(screen.getByRole("link", { name: /Back to batch/ }));
    expect(location()).toBe("/projects/p1/batches/b1");
  });
  it("undo and redo follow the editor history and the badge returns to Saved", async () => {
    const { user } = renderStudio({ api: studioApi(), panel: "subtitles" });
    const field = await screen.findByLabelText("Translated text");
    const before = (field as HTMLTextAreaElement).value;
    const undo = screen.getByRole("button", { name: "Undo" });
    const redo = screen.getByRole("button", { name: "Redo" });
    expect(undo).toBeDisabled(); expect(redo).toBeDisabled();
    fireEvent.change(field, { target: { value: "Đổi" } });
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    await user.click(undo);
    expect(screen.getByLabelText("Translated text")).toHaveValue(before);
    expect(screen.getByText("Saved")).toBeInTheDocument();
    expect(redo).toBeEnabled();
    await user.click(redo);
    expect(screen.getByLabelText("Translated text")).toHaveValue("Đổi");
  });
  it("finishes loading when a job event for the video arrives while the video is still loading, then re-reads it once", async () => {
    // The first read is held back; any later read returns the video as the job left it.
    const api = studioApi().on("GET", "/sources/s1", fx.sourceDetail({ source: { id: "s1", title: "After the event" }, extraction_config: null }));
    const detail = api.defer("GET", "/sources/s1");
    const { events } = renderStudio({ api, panel: "subtitles" });
    const reads = () => api.calls.filter((c) => c.method === "GET" && c.path === "/sources/s1").length;
    await waitFor(() => expect(reads()).toBe(1));
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    act(() => events.sockets[0].emit({ source_video_id: "s1", event_type: "state_changed", state: "running" }));
    act(() => events.sockets[0].emit({ source_video_id: "s1", event_type: "state_changed", state: "completed" }));
    expect(reads()).toBe(1);
    await act(async () => { detail.resolve(fx.sourceDetail({ source: { id: "s1", title: "Before the event" }, extraction_config: null })); });
    expect(await screen.findByRole("button", { name: "Subtitles" })).toHaveAttribute("aria-pressed", "true");
    const crumbs = within(screen.getByRole("navigation", { name: "Breadcrumb" }));
    expect(await crumbs.findByText("After the event")).toBeInTheDocument();
    expect(reads()).toBe(2);
  });
  it("paths.source builds the studio URL", () => {
    expect(paths.source("p 1", "s/1")).toBe("/projects/p%201/sources/s%2F1");
    expect(paths.source("p1", "s1", "ai")).toBe("/projects/p1/sources/s1?panel=ai");
  });
});
