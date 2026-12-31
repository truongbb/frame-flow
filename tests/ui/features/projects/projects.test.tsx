import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { fx } from "../../support/fixtures";
import { recentProjectIds, recordRecentProject } from "@/features/projects/recent";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { translateIn } from "@/i18n";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); });

describe("projects", () => {
  it("opens project cards in the recap flow when selected from Video recaptions", async () => {
    const api = createMockApi().on("GET", "/projects", [fx.project()])
      .on("GET", "/capabilities", { ai_recap_studio: true });
    renderApp({ route: "/?workflow=recap", api });
    expect(await screen.findByRole("link", { name: "Open Alpha" })).toHaveAttribute("href", "/projects/p1/recap");
    expect(screen.getByRole("heading", { level: 1, name: "Video recaptions" })).toBeVisible();
  });
  it("explains when the recap flow is disabled without opening standard project cards", async () => {
    const api = createMockApi().on("GET", "/projects", [fx.project()])
      .on("GET", "/capabilities", { ai_recap_studio: false });
    renderApp({ route: "/?workflow=recap", api });
    expect(await screen.findByText("Video recaptions is not available in this app configuration.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Open Alpha" })).toBeNull();
  });
  it("hides recap project actions if refreshing capabilities fails", async () => {
    const api = createMockApi().on("GET", "/projects", [fx.project()])
      .on("GET", "/capabilities", { ai_recap_studio: true });
    renderApp({ route: "/?workflow=recap", api });
    await screen.findByRole("link", { name: "Open Alpha" });
    api.fail("GET", "/capabilities", { status: 500, code: "INTERNAL_ERROR", message: "Capability check failed" });
    act(() => useConnectionStore.setState((state) => ({ generation: state.generation + 1 })));
    expect(await screen.findByText("Capability check failed")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Open Alpha" })).toBeNull();
    expect(screen.queryByRole("button", { name: "New project" })).toBeNull();
  });
  it("keeps the recap flow when creating a project from its project picker", async () => {
    const created = fx.project({ id: "p9", name: "Recap", root_path: "/recap" });
    const api = createMockApi().on("GET", "/projects", []).on("GET", "/capabilities", { ai_recap_studio: true })
      .on("POST", "/projects", created).on("GET", "/projects/p9", created).on("GET", "/projects/p9/recap", []);
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/recap") });
    const { user, location } = renderApp({ route: "/?workflow=recap", api, native });
    await user.click(await screen.findByRole("button", { name: "New project" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Recap");
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(location()).toBe("/projects/p9/recap"));
  });
  it("lists recent projects first and drops missing recent ids", async () => {
    recordRecentProject("p2", "2026-12-11T08:00:00.000Z"); recordRecentProject("gone", "2026-12-11T09:00:00.000Z");
    const api = createMockApi().on("GET", "/projects", [fx.project({ id: "p1", name: "Alpha" }), fx.project({ id: "p2", name: "Beta", root_path: "/b" })]);
    renderApp({ route: "/", api });
    const recent = await screen.findByRole("list", { name: "Recent" });
    expect(within(recent).getByText("Beta")).toBeVisible();
    expect(within(recent).queryByText("Alpha")).toBeNull();
    expect(within(screen.getByRole("list", { name: "All projects" })).getByText("Alpha")).toBeVisible();
    expect(within(recent).getByRole("link", { name: "Open Beta" })).toHaveAttribute("href", "/projects/p2");
    await waitFor(() => expect(recentProjectIds()).toEqual(["p2"]));
  });
  it("sums up each project on its card and follows its jobs", async () => {
    const summary = { batch_count: 2, video_count: 12, completed_count: 4, running_count: 1, attention_count: 3, failed_count: 0, last_activity_at: "2026-12-11T08:00:00Z" };
    const api = createMockApi().on("GET", "/projects", [fx.project({ id: "p1", name: "Alpha" })]).on("GET", "/projects/p1/summary", summary);
    renderApp({ route: "/", api });
    const card = await screen.findByRole("link", { name: "Open Alpha" });
    await waitFor(() => expect(card).toHaveTextContent("4/12 exported"));
    expect(card).toHaveTextContent("2 batches");
    expect(card).toHaveTextContent("12 videos");
    expect(card).toHaveTextContent("1 running");
    expect(card).toHaveTextContent("3 to review");
    expect(card).not.toHaveTextContent("failed");
  });
  it("renders the projects screen in Vietnamese", async () => {
    renderApp({ route: "/", api: createMockApi().on("GET", "/projects", [fx.project()]), locale: "vi" });
    expect(await screen.findByRole("heading", { level: 1, name: translateIn("vi", "projects.list.title") })).toBeVisible();
    expect(screen.getByRole("button", { name: translateIn("vi", "projects.list.new") })).toBeVisible();
  });
  it("keeps a long project path on one line with the full path in its title", async () => {
    const long = "/Users/x/" + "very-long-folder/".repeat(12) + "Alpha";
    renderApp({ route: "/", api: createMockApi().on("GET", "/projects", [fx.project({ root_path: long })]) });
    expect(await screen.findByTitle(long)).toHaveClass("truncate");
  });
  it("keeps recent projects while switching from a filtered activity result to the full library", async () => {
    recordRecentProject("p1", "2026-12-11T09:00:00.000Z");
    recordRecentProject("p2", "2026-12-11T08:00:00.000Z");
    const alpha = fx.project({ id: "p1", name: "Alpha" });
    const beta = fx.project({ id: "p2", name: "Beta" });
    const api = createMockApi().on("GET", "/projects?activity=downloading", [alpha]);
    const all = api.defer("GET", "/projects");
    const { user } = renderApp({ route: "/?view=downloading", api });
    expect(await screen.findByRole("link", { name: "Open Alpha" })).toBeVisible();
    await user.click(screen.getByRole("link", { name: "Projects" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects")).toBe(true));
    expect(recentProjectIds()).toEqual(["p1", "p2"]);
    await act(async () => { all.resolve([alpha, beta]); });
    expect(await screen.findByRole("link", { name: "Open Beta" })).toBeVisible();
    expect(recentProjectIds()).toEqual(["p1", "p2"]);
  });
  it("refreshes active projects after a job finishes and shows an activity-specific empty state", async () => {
    const api = createMockApi().on("GET", "/projects?activity=downloading", [fx.project()]);
    const { events } = renderApp({ route: "/?view=downloading", api });
    expect(await screen.findByRole("link", { name: "Open Alpha" })).toBeVisible();
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    api.on("GET", "/projects?activity=downloading", []);
    act(() => events.sockets[0].emit({ project_id: "p1", source_video_id: "s1", batch_id: "b1", job_id: "download-finished", job_revision: 3, state: "completed", step: "Completed", progress: 1 }));
    expect(await screen.findByRole("heading", { name: "No active downloads" })).toBeVisible();
    expect(screen.queryByText("Start with a place", { exact: false })).toBeNull();
    expect(api.calls.filter((c) => c.path === "/projects?activity=downloading").length).toBeGreaterThan(1);
  });
  it("creates a project from the chosen folder and opens it", async () => {
    const created = fx.project({ id: "p9", name: "Kênh 1", root_path: "/Users/x/Dự án" });
    const api = createMockApi().on("GET", "/projects", []).on("POST", "/projects", created).on("GET", "/projects/p9", created)
      .on("GET", "/projects/p9/sources?limit=50", { items: [], next_cursor: null });
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Users/x/Dự án") });
    const { user, location } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: /New project/ }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Create" })).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Name"), "Kênh 1");
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    expect(within(dialog).getByLabelText("Folder")).toHaveValue("/Users/x/Dự án");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Kênh 1", root_path: "/Users/x/Dự án" });
    await waitFor(() => expect(location()).toBe("/projects/p9"));
    await waitFor(() => expect(recentProjectIds()[0]).toBe("p9"));
  });
  it("returns focus to New project when the create dialog is dismissed", async () => {
    const { user } = renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []) });
    const trigger = await screen.findByRole("button", { name: "New project" });
    await user.click(trigger);
    expect(screen.getByRole("dialog", { name: "New project" })).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(trigger).toHaveFocus());
  });
  it("shows the root_path field error for PROJECT_ROOT_INVALID", async () => {
    const api = createMockApi().on("GET", "/projects", []).fail("POST", "/projects", { status: 422, code: "PROJECT_ROOT_INVALID", field_errors: { "body.root_path": ["The directory is not writable."] } });
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/ro") });
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: /New project/ }));
    await user.type(screen.getByLabelText("Name"), "Draft");
    await user.click(screen.getByRole("button", { name: "Choose folder…" }));
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("The directory is not writable.")).toBeVisible();
    expect(screen.getByLabelText("Folder")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Folder")).toHaveAccessibleDescription("The directory is not writable.");
    expect(screen.getByRole("dialog")).toBeVisible();
  });
  it("offers to open the existing project on DUPLICATE_PROJECT_ROOT", async () => {
    const existing = fx.project({ id: "p3", name: "Existing", root_path: "/dup" });
    const api = createMockApi().on("GET", "/projects", [existing]).fail("POST", "/projects", { status: 409, code: "DUPLICATE_PROJECT_ROOT" })
      .on("GET", "/projects/p3", existing).on("GET", "/projects/p3/sources?limit=50", { items: [], next_cursor: null });
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/dup") });
    const { user, location } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: /New project/ }));
    await user.type(screen.getByLabelText("Name"), "Again");
    await user.click(screen.getByRole("button", { name: "Choose folder…" }));
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText(/This folder is already a project/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Open it" }));
    await waitFor(() => expect(location()).toBe("/projects/p3"));
  });
  it("shows Project not found and forgets it on 404", async () => {
    recordRecentProject("p1", "2026-12-11T08:00:00.000Z");
    const api = createMockApi().fail("GET", "/projects/p1", { status: 404, code: "NOT_FOUND" });
    renderApp({ route: "/projects/p1", api });
    expect(await screen.findByText("Project not found")).toBeVisible();
    expect(screen.getByRole("link", { name: "Back to Projects" })).toHaveAttribute("href", "/");
    expect(recentProjectIds()).toEqual([]);
  });
  it("reloads the current project when the connection generation changes", async () => {
    const sidecar = createFakeSidecar({ state: "ready", port: 5000 }, { token: "a" });
    const api = createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/projects/p1/sources?limit=50", { items: [], next_cursor: null });
    renderApp({ route: "/projects/p1", api, sidecar });
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/projects/p1")).toHaveLength(1));
    act(() => sidecar.setState({ state: "ready", port: 5001 }, { token: "b" }));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/projects/p1")).toHaveLength(2));
  });
});
