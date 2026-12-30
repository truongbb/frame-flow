import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { translateIn } from "@/i18n";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); });

const EMPTY_BATCHES = { items: [], total: 0, next_cursor: null };
const missing = () => fx.project({ id: "p1", name: "Alpha", root_path: "/Old/Alpha", available: false });

describe("open project", () => {
  it("opens the chosen folder through the engine and shows the real card without navigating", async () => {
    const opened = fx.project({ id: "p7", name: "Moved", root_path: "/New/Moved" });
    let listed = false;
    const titles: (string | undefined)[] = [];
    const native = createFakeNative({ pickDirectory: (title) => { titles.push(title); return Promise.resolve("/New/Moved"); } });
    const api = createMockApi().on("GET", "/projects", () => (listed ? [opened] : []))
      .on("POST", "/projects/open", () => { listed = true; return opened; })
      .on("GET", "/projects/p7/summary", { batch_count: 0, video_count: 0, completed_count: 0, running_count: 0, attention_count: 0, failed_count: 0, last_activity_at: null });
    const { user, location } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Open project" }));
    expect(await screen.findByRole("link", { name: "Open Moved" })).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("group", { name: "Moved (opening)" })).toBeNull());
    expect(screen.getAllByRole("link", { name: "Open Moved" })).toHaveLength(1);
    expect(location()).toBe("/");
    expect(api.calls.find((c) => c.path === "/projects/open")).toMatchObject({ method: "POST", body: { root_path: "/New/Moved" } });
    expect(titles).toEqual(["Choose the project folder to open"]);
  });

  it("does nothing when the picker is cancelled", async () => {
    const api = createMockApi().on("GET", "/projects", []);
    const { user, location } = renderApp({ route: "/", api });
    await user.click(await screen.findByRole("button", { name: "Open project" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Open project" })).toBeEnabled());
    expect(api.calls.some((c) => c.path === "/projects/open")).toBe(false);
    expect(screen.queryByText("Opening project…")).toBeNull();
    expect(location()).toBe("/");
  });

  it("keeps the button enabled and shows no loading while the picker is open", async () => {
    let release!: (root: string | null) => void;
    const native = createFakeNative({ pickDirectory: () => new Promise<string | null>((resolve) => { release = resolve; }) });
    const api = createMockApi().on("GET", "/projects", []);
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Open project" }));
    expect(screen.getByRole("button", { name: "Open project" })).toBeEnabled();
    expect(screen.queryByText("Opening project…")).toBeNull();
    expect(screen.queryByRole("group", { name: /opening/ })).toBeNull();
    await act(async () => { release(null); });
    expect(screen.getByRole("button", { name: "Open project" })).toBeEnabled();
  });

  it("shows a placeholder card with disabled actions while the request is pending", async () => {
    const opened = fx.project({ id: "p7", name: "Moved", root_path: "/New/Moved" });
    let listed = false;
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/New/Moved/") });
    const api = createMockApi().on("GET", "/projects", () => (listed ? [opened] : []))
      .on("GET", "/projects/p7/summary", { batch_count: 0, video_count: 0, completed_count: 0, running_count: 0, attention_count: 0, failed_count: 0, last_activity_at: null });
    const pending = api.defer("POST", "/projects/open");
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Open project" }));
    const card = await screen.findByRole("group", { name: "Moved (opening)" });
    expect(within(card).getByText("Opening project…")).toBeVisible();
    expect(within(card).getByTitle("/New/Moved/")).toBeVisible();
    expect(within(card).getByRole("button", { name: "Move project Moved" })).toBeDisabled();
    expect(within(card).getByRole("button", { name: "Delete project Moved" })).toBeDisabled();
    expect(screen.queryByRole("link", { name: /Moved/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Open project" })).toBeEnabled();
    listed = true;
    await act(async () => { pending.resolve(opened); });
    expect(await screen.findByRole("link", { name: "Open Moved" })).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("group", { name: "Moved (opening)" })).toBeNull());
  });

  it("opens several folders at once, each with its own placeholder and request", async () => {
    const one = fx.project({ id: "p1", name: "One", root_path: "/A/One" });
    const two = fx.project({ id: "p2", name: "Two", root_path: "/A/Two" });
    const roots = ["/A/One", "/A/Two"];
    let listed: typeof one[] = [];
    const native = createFakeNative({ pickDirectory: () => Promise.resolve(roots.shift() ?? null) });
    const summary = { batch_count: 0, video_count: 0, completed_count: 0, running_count: 0, attention_count: 0, failed_count: 0, last_activity_at: null };
    const api = createMockApi().on("GET", "/projects", () => listed)
      .on("GET", "/projects/p1/summary", summary).on("GET", "/projects/p2/summary", summary);
    const first = api.defer("POST", "/projects/open");
    const second = api.defer("POST", "/projects/open");
    const { user } = renderApp({ route: "/", api, native });
    const button = await screen.findByRole("button", { name: "Open project" });
    await user.click(button);
    await user.click(button);
    expect(await screen.findByRole("group", { name: "One (opening)" })).toBeVisible();
    expect(await screen.findByRole("group", { name: "Two (opening)" })).toBeVisible();
    expect(api.calls.filter((c) => c.path === "/projects/open").map((c) => (c.body as { root_path: string }).root_path)).toEqual(["/A/One", "/A/Two"]);
    listed = [two];
    await act(async () => { second.resolve(two); });
    expect(await screen.findByRole("link", { name: "Open Two" })).toBeVisible();
    expect(screen.getByRole("group", { name: "One (opening)" })).toBeVisible();
    listed = [one, two];
    await act(async () => { first.resolve(one); });
    expect(await screen.findByRole("link", { name: "Open One" })).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("group", { name: /opening/ })).toBeNull());
  });

  it("shows the engine error inline on the placeholder and removes it when dismissed", async () => {
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Random") });
    const api = createMockApi().on("GET", "/projects", []).fail("POST", "/projects/open", { status: 422, code: "PROJECT_ROOT_INVALID" });
    const { user, location } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Open project" }));
    const card = await screen.findByRole("group", { name: "Random (could not be opened)" });
    expect(within(card).getByRole("alert")).toHaveTextContent("That folder cannot be used as a project folder.");
    expect(within(card).queryByText("Opening project…")).toBeNull();
    expect(location()).toBe("/");
    await user.click(within(card).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("group", { name: "Random (could not be opened)" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("renders the open button in Vietnamese", async () => {
    renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []), locale: "vi" });
    expect(await screen.findByRole("button", { name: translateIn("vi", "projects.open.button") })).toBeVisible();
  });
});

describe("a project whose folder is missing", () => {
  it("is not a link and offers Locate folder and Delete", async () => {
    const api = createMockApi().on("GET", "/projects", [missing(), fx.project({ id: "p2", name: "Beta", root_path: "/b" })]);
    renderApp({ route: "/", api });
    const card = await screen.findByRole("group", { name: "Alpha (folder not found)" });
    expect(screen.queryByRole("link", { name: "Open Alpha" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open Beta" })).toBeVisible();
    expect(within(card).getByText("Folder not found")).toBeVisible();
    expect(within(card).getByTitle("/Old/Alpha")).toBeVisible();
    expect(within(card).getByRole("button", { name: "Locate folder for Alpha" })).toBeEnabled();
    expect(within(card).getByRole("button", { name: "Delete project Alpha" })).toBeVisible();
    expect(within(card).queryByRole("button", { name: /Move project/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Move project Beta" })).toBeVisible();
  });

  it("reconnects the same project from the folder the user picks and keeps the user on the list", async () => {
    const located = fx.project({ id: "p1", name: "Alpha", root_path: "/New/Alpha" });
    let found = false;
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/New/Alpha") });
    const api = createMockApi().on("GET", "/projects", () => [found ? located : missing()])
      .on("POST", "/projects/open", () => { found = true; return located; })
      .on("GET", "/projects/p1/summary", { batch_count: 0, video_count: 0, completed_count: 0, running_count: 0, attention_count: 0, failed_count: 0, last_activity_at: null });
    const { user, location } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Locate folder for Alpha" }));
    expect(await screen.findByRole("link", { name: "Open Alpha" })).toBeVisible();
    expect(location()).toBe("/");
    expect(api.calls.find((c) => c.path === "/projects/open")?.body).toEqual({ root_path: "/New/Alpha", project_id: "p1" });
  });

  it("shows loading on the card only after the folder is chosen, with its buttons disabled", async () => {
    let release!: (root: string | null) => void;
    const native = createFakeNative({ pickDirectory: () => new Promise<string | null>((resolve) => { release = resolve; }) });
    const api = createMockApi().on("GET", "/projects", [missing(), fx.project({ id: "p2", name: "Beta", root_path: "/b" })])
      .on("GET", "/projects/p1/summary", { batch_count: 0, video_count: 0, completed_count: 0, running_count: 0, attention_count: 0, failed_count: 0, last_activity_at: null });
    const pending = api.defer("POST", "/projects/open");
    const { user } = renderApp({ route: "/", api, native });
    const card = await screen.findByRole("group", { name: "Alpha (folder not found)" });
    await user.click(within(card).getByRole("button", { name: "Locate folder for Alpha" }));
    expect(within(card).getByRole("button", { name: "Locate folder for Alpha" })).toBeEnabled();
    expect(within(card).queryByText("Opening project…")).toBeNull();
    await act(async () => { release("/New/Alpha"); });
    expect(await within(card).findByText("Opening project…")).toBeVisible();
    expect(within(card).getByRole("button", { name: "Locate folder for Alpha" })).toBeDisabled();
    expect(within(card).getByRole("button", { name: "Delete project Alpha" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move project Beta" })).toBeEnabled();
    await act(async () => { pending.reject(new Error("stop")); });
    await waitFor(() => expect(within(card).queryByText("Opening project…")).toBeNull());
  });

  it("keeps the card and shows the error when the chosen folder does not match", async () => {
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Other") });
    const api = createMockApi().on("GET", "/projects", [missing()]).fail("POST", "/projects/open", { status: 422, code: "PROJECT_ROOT_INVALID" });
    const { user } = renderApp({ route: "/", api, native });
    const card = await screen.findByRole("group", { name: "Alpha (folder not found)" });
    await user.click(within(card).getByRole("button", { name: "Locate folder for Alpha" }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("That folder cannot be used as a project folder.");
  });

  it("shows a full-page state with the same actions when opened directly", async () => {
    const api = createMockApi().on("GET", "/projects/p1", missing());
    renderApp({ route: "/projects/p1", api });
    expect(await screen.findByRole("heading", { name: "Project folder not found" })).toBeVisible();
    expect(screen.getByText(/\/Old\/Alpha/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Locate folder" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Delete project Alpha" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Back to Projects" })).toHaveAttribute("href", "/");
  });

  it("shows the same state when the project request fails with PROJECT_FOLDER_MISSING", async () => {
    const api = createMockApi().fail("GET", "/projects/p1", { status: 409, code: "PROJECT_FOLDER_MISSING" });
    renderApp({ route: "/projects/p1", api });
    expect(await screen.findByRole("heading", { name: "Project folder not found" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Locate folder" })).toBeVisible();
  });

  it("reopens the project in place after locating it from the full-page state", async () => {
    const located = fx.project({ id: "p1", name: "Alpha", root_path: "/New/Alpha" });
    let found = false;
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/New/Alpha") });
    const api = createMockApi().on("GET", "/projects/p1", () => (found ? located : missing()))
      .on("POST", "/projects/open", () => { found = true; return located; })
      .on("GET", "/projects/p1/batches?limit=20&offset=0", EMPTY_BATCHES);
    const { user, location } = renderApp({ route: "/projects/p1", api, native });
    await user.click(await screen.findByRole("button", { name: "Locate folder" }));
    expect(await screen.findByRole("heading", { name: "Alpha" })).toBeVisible();
    expect(location()).toBe("/projects/p1");
    expect(api.calls.find((c) => c.path === "/projects/open")?.body).toEqual({ root_path: "/New/Alpha", project_id: "p1" });
  });
});

describe("move project", () => {
  it("moves the folder into the chosen destination and refreshes the list", async () => {
    let root = "/Users/x/Alpha";
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Volumes/Big") });
    const api = createMockApi().on("GET", "/projects", () => [fx.project({ id: "p1", name: "Alpha", root_path: root })])
      .on("POST", "/projects/p1/move", () => { root = "/Volumes/Big/Alpha"; return fx.project({ id: "p1", name: "Alpha", root_path: root }); });
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Move project Alpha" }));
    const dialog = screen.getByRole("dialog", { name: "Move project" });
    expect(within(dialog).getByLabelText("Current location")).toHaveValue("/Users/x/Alpha");
    expect(within(dialog).getByRole("button", { name: "Move project" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    expect(within(dialog).getByLabelText("Move into")).toHaveValue("/Volumes/Big");
    expect(dialog).toHaveTextContent("/Volumes/Big/Alpha");
    await user.click(within(dialog).getByRole("button", { name: "Move project" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.calls.find((c) => c.path === "/projects/p1/move")).toMatchObject({ method: "POST", body: { destination: "/Volumes/Big" } });
    expect(await screen.findByTitle("/Volumes/Big/Alpha")).toBeVisible();
  });

  it("shows the engine error inside the dialog and keeps it open", async () => {
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Volumes/Big") });
    const api = createMockApi().on("GET", "/projects", [fx.project()])
      .fail("POST", "/projects/p1/move", { status: 409, code: "PROJECT_BUSY", message: "Stop the running jobs first" });
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Move project Alpha" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    await user.click(within(dialog).getByRole("button", { name: "Move project" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("The project is busy");
    expect(within(dialog).getByRole("button", { name: "Move project" })).toBeEnabled();
    expect(screen.getByRole("dialog")).toBeVisible();
  });

  it("cannot be closed while the move runs", async () => {
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Volumes/Big") });
    const api = createMockApi().on("GET", "/projects", [fx.project()]);
    const pending = api.defer("POST", "/projects/p1/move");
    const { user } = renderApp({ route: "/", api, native });
    await user.click(await screen.findByRole("button", { name: "Move project Alpha" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    await user.click(within(dialog).getByRole("button", { name: "Move project" }));
    expect(await within(dialog).findByRole("button", { name: "Moving…" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(within(dialog).queryByRole("button", { name: "Close" })).toBeNull();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeVisible();
    await act(async () => { pending.resolve(fx.project({ id: "p1", name: "Alpha", root_path: "/Volumes/Big/Alpha" })); });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("disables moving while the engine is already moving the project", async () => {
    renderApp({ route: "/", api: createMockApi().on("GET", "/projects", [fx.project({ moving: true })]) });
    expect(await screen.findByRole("button", { name: "Move project Alpha" })).toBeDisabled();
  });

  it("moves from the project page and refreshes the shown path", async () => {
    const native = createFakeNative({ pickDirectory: () => Promise.resolve("/Volumes/Big") });
    const api = createMockApi().on("GET", "/projects/p1", fx.project({ id: "p1", name: "Alpha", root_path: "/Users/x/Alpha" }))
      .on("GET", "/projects/p1/batches?limit=20&offset=0", EMPTY_BATCHES)
      .on("POST", "/projects/p1/move", fx.project({ id: "p1", name: "Alpha", root_path: "/Volumes/Big/Alpha" }));
    const { user } = renderApp({ route: "/projects/p1", api, native });
    await user.click(await screen.findByRole("button", { name: "Move" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Choose folder…" }));
    await user.click(within(dialog).getByRole("button", { name: "Move project" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByTitle("/Volumes/Big/Alpha")).toBeVisible();
  });
});
