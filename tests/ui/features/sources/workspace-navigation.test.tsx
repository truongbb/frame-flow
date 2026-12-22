import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, Link, Route, RouterProvider, Routes } from "react-router";
import { AppProviders } from "@/app/providers";
import { EngineGate, SidecarGate } from "@/app/SidecarGate";
import { projectChildRoutes } from "@/app/routes";
import { ProjectRoute } from "@/features/projects/ProjectRoute";
import { createFakeNative } from "../../support/fake-native";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { createFakeEvents } from "../../support/fake-events";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "../editor/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

describe("source workspace navigation", () => {
  it("remounts an unsaved setup draft when the source route parameter changes", async () => {
    const first = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const second = fixtureEditorState({ project_id: "p1", source_id: "s2", render_spec: { ...first.render_spec, subtitle_style: { ...first.render_spec!.subtitle_style!, font_size_px: 96 } } });
    const api = createMockApi().on("GET", "/projects/p1", fx.project())
      .on("GET", "/sources/s1", fx.sourceDetail({ source: { title: "First video" } }))
      .on("GET", "/sources/s1/editor", first)
      .on("GET", "/sources/s2", fx.sourceDetail({ source: { id: "s2", title: "Second video" } }))
      .on("GET", "/sources/s2/editor", second);
    const events = createFakeEvents({ autoAuthenticate: true });
    render(<AppProviders sidecar={createFakeSidecar({ state: "ready", port: 5000 })} createApi={() => api} native={createFakeNative()} connectEvents={events.connect}>
      <SidecarGate><RouterProvider router={createMemoryRouter([{ path: "*", element: <EngineGate><Routes><Route path="/projects/:projectId/*" element={<ProjectRoute><Link to="/projects/p1/sources/s2/setup">Switch source</Link><Routes>{projectChildRoutes()}</Routes></ProjectRoute>} /></Routes></EngineGate> }], { initialEntries: ["/projects/p1/sources/s1/setup"] })} /></SidecarGate>
    </AppProviders>);
    await screen.findByRole("heading", { name: "First video" });
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "72" } });
    fireEvent.click(screen.getByRole("link", { name: "Switch source" }));
    await screen.findByRole("heading", { name: "Second video" });
    expect(screen.getByLabelText("Subtitle size (px)")).toHaveValue(96);
  });
  it.each([
    ["/projects/p1/sources/s1/editor", "Editor", "Duyệt"],
    ["/projects/p1/sources/s1/editor?view=approve", "Duyệt", "Editor"],
  ])("marks only one of Editor and Duyệt as current on %s", async (route, current, other) => {
    const editor = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = createMockApi()
      .on("GET", "/projects/p1", fx.project())
      .on("GET", "/sources/s1", fx.sourceDetail({ effective_workflow_mode: "ai_auto" } as never))
      .on("GET", "/sources/s1/editor", editor)
      .on("GET", "/sources/s1/preview", fixturePreview(editor));
    renderApp({ route, api });
    const tabs = await screen.findByRole("navigation", { name: "Source work areas" });
    const currentLink = await within(tabs).findByRole("link", { name: current });
    expect(currentLink).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: other })).not.toHaveAttribute("aria-current");
  });
  it("shares source tabs and returns from a dirty editor to Projects even if draft storage is full", async () => {
    const editor = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = createMockApi()
      .on("GET", "/projects", [fx.project()])
      .on("GET", "/projects/p1", fx.project())
      .on("GET", "/sources/s1", fx.sourceDetail())
      .on("GET", "/sources/s1/editor", editor)
      .on("GET", "/sources/s1/preview", fixturePreview(editor));
    const app = renderApp({ route: "/projects/p1/sources/s1/editor", api });
    const tabs = await screen.findByRole("navigation", { name: "Source work areas" });
    expect(within(tabs).getByRole("link", { name: "Editor" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByRole("link", { name: /Back to batch/ })).toHaveAttribute("href", "/projects/p1/batches/b1");
    await screen.findByRole("grid", { name: "Subtitles" });
    fireEvent.change(screen.getByLabelText("Translated text"), { target: { value: "An edited subtitle" } });
    const original = Storage.prototype.setItem;
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (key.startsWith("frameflow.editor.draft")) throw new DOMException("Full", "QuotaExceededError");
      return original.call(this, key, value);
    });
    try {
      await app.user.click(within(screen.getByRole("navigation", { name: "Breadcrumb" })).getByRole("link", { name: "Workspace" }));
      expect(await screen.findByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
      expect(app.location()).toBe("/");
      await waitFor(() => expect(screen.queryByRole("grid", { name: "Subtitles" })).toBeNull());
    } finally { spy.mockRestore(); }
  });
});
