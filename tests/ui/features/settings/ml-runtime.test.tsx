import { beforeEach, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { fx } from "../../support/fixtures";
import { resetStores, settingsApi } from "./settings-support";
import { useConnectionStore } from "@/lib/connection-store";
import type { MlRuntimeView } from "@/lib/api/types";

beforeEach(resetStores);

const view = (over: Partial<MlRuntimeView> = {}): MlRuntimeView => ({
  state: "missing", job_id: null, download_bytes: 514_434_099, detail: null, other_jobs_active: false, ...over,
});
const DIALOG = { name: "Prepare local processing" };

it("offers the libraries on launch even after the model prompt was seen, and installs them before models", async () => {
  const model = fx.model({ model_id: "ocr-default", license: "MIT", status: "not_installed" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] }).on("GET", "/runtime/ml", view());
  api.on("POST", "/runtime/ml/install", () => view({ state: "installing", job_id: "rt-job" }));
  api.on("POST", "/models/ocr-default/install", { model_id: "ocr-default", status: "installing", job_id: "m-job" });
  const { user } = renderApp({ route: "/", api, onboarding: true });
  const dialog = await screen.findByRole("dialog", DIALOG);
  expect(within(dialog).getByText(/Local processing libraries · 490.6 MB/)).toBeVisible();
  await user.click(within(dialog).getByRole("button", { name: "Install" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const posts = api.calls.filter((c) => c.method === "POST").map((c) => c.path);
  expect(posts).toEqual(["/runtime/ml/install", "/models/ocr-default/install"]);
  expect(await screen.findByRole("complementary", { name: "Library installation" })).toBeVisible();
});

it("Later closes the prompt for this launch only", async () => {
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "damaged", detail: "file changed" }));
  const first = renderApp({ route: "/", api });  // model prompt already "seen"
  const dialog = await screen.findByRole("dialog", DIALOG);
  await first.user.click(within(dialog).getByRole("button", { name: "Later" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  first.unmount();
  renderApp({ route: "/", api });  // next launch
  expect(await screen.findByRole("dialog", DIALOG)).toBeVisible();
});

it("shows nothing for builds that bundle the libraries", async () => {
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "not_needed", download_bytes: null }));
  renderApp({ route: "/", api });
  await waitFor(() => expect(api.calls.some((c) => c.path === "/runtime/ml")).toBe(true));
  expect(screen.queryByRole("dialog")).toBeNull();
  const settings = renderApp({ route: "/settings?section=models", api });
  expect(await settings.findByRole("heading", { name: "Models" })).toBeVisible();
  expect(screen.queryByRole("group", { name: "Local processing libraries" })).toBeNull();
});

it("restarts the engine once the install completes when nothing else is running", async () => {
  const restartEngine = vi.fn();
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "installing", job_id: "rt-job" }));
  const { events } = renderApp({ route: "/", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  expect(await screen.findByRole("complementary", { name: "Library installation" })).toBeVisible();
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  api.on("GET", "/runtime/ml", view({ state: "restart_required" }));
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "rt-job", job_revision: 2, state: "completed", step: "Restart to finish", progress: 1 }));
  await waitFor(() => expect(restartEngine).toHaveBeenCalledTimes(1));
});

it("waits for running work before restarting and says so", async () => {
  const restartEngine = vi.fn();
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "installing", job_id: "rt-job" }));
  const { events } = renderApp({ route: "/", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: true }));
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "rt-job", job_revision: 2, state: "completed", step: "Restart to finish", progress: 1 }));
  expect(await screen.findByText(/Restart the engine to finish/)).toBeVisible();
  expect(restartEngine).not.toHaveBeenCalled();
});

it.each([
  ["missing", "Install"],
  ["mismatch", "Install"],
  ["damaged", "Reinstall"],
] as const)("Settings row offers %s → %s", async (state, button) => {
  const api = settingsApi().on("GET", "/runtime/ml", view({ state }));
  api.on("POST", "/runtime/ml/install", view({ state: "installing", job_id: "rt-job" }));
  const { user } = renderApp({ route: "/settings?section=models", api });
  const row = await screen.findByRole("group", { name: "Local processing libraries" });
  await user.click(within(row).getByRole("button", { name: button }));
  expect(api.calls.some((c) => c.method === "POST" && c.path === "/runtime/ml/install")).toBe(true);
});

it("Settings row offers a restart when the install is waiting for one", async () => {
  const restartEngine = vi.fn();
  const api = settingsApi().on("GET", "/runtime/ml", view({ state: "restart_required" }));
  const { user } = renderApp({ route: "/settings?section=models", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  const row = await screen.findByRole("group", { name: "Local processing libraries" });
  await user.click(within(row).getByRole("button", { name: "Restart engine" }));
  expect(restartEngine).toHaveBeenCalledTimes(1);
});

it("Diagnostics verifies every installed library file on request", async () => {
  const api = settingsApi()
    .on("GET", "/runtime/ml", view({ state: "installed" }))
    .on("POST", "/runtime/ml/verify", { ok: true, detail: null, checked_files: 1234 });
  const { user } = renderApp({ route: "/settings?section=models", api });
  const row = await screen.findByRole("group", { name: "Local processing libraries" });
  await user.click(within(row).getByRole("button", { name: "Verify files" }));
  expect(await within(row).findByText("All 1234 files match.")).toBeVisible();
});

it("restarts once the queued model installs finish after the libraries", async () => {
  const restartEngine = vi.fn();
  const model = fx.model({ model_id: "ocr-default", license: "MIT", status: "not_installed", install_job_id: "m-job" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] })
    .on("GET", "/runtime/ml", view({ state: "installing", job_id: "rt-job" }));
  const { events } = renderApp({ route: "/", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: true }));
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "rt-job", job_revision: 2, state: "completed", step: "Restart to finish", progress: 1 }));
  expect(await screen.findByText(/Restart the engine to finish/)).toBeVisible();
  expect(restartEngine).not.toHaveBeenCalled();
  api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: false }));
  api.on("GET", "/models", { models: [{ ...model, status: "installed", install_job_id: null }] });
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "m-job", job_revision: 3, state: "completed", step: "Installed", progress: 1 }));
  await waitFor(() => expect(restartEngine).toHaveBeenCalledTimes(1));
});

it("keeps checking while a restart is pending and restarts when unrelated work finishes", async () => {
  const restartEngine = vi.fn();
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "installing", job_id: "rt-job" }));
  const { events } = renderApp({ route: "/", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: true }));  // e.g. a render job
    act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "rt-job", job_revision: 2, state: "completed", step: "Restart to finish", progress: 1 }));
    expect(await screen.findByText(/Restart the engine to finish/)).toBeVisible();
    expect(restartEngine).not.toHaveBeenCalled();
    api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: false }));  // the render finished
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    await waitFor(() => expect(restartEngine).toHaveBeenCalledTimes(1));
  } finally { vi.useRealTimers(); }
});

it("a failed status check does not cancel a pending restart", async () => {
  const restartEngine = vi.fn();
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/runtime/ml", view({ state: "installing", job_id: "rt-job" }));
  const { events } = renderApp({ route: "/", api });
  act(() => useConnectionStore.setState({ restartEngine }));
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: true }));
    act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "rt-job", job_revision: 2, state: "completed", step: "Restart to finish", progress: 1 }));
    expect(await screen.findByText(/Restart the engine to finish/)).toBeVisible();
    api.fail("GET", "/runtime/ml", { status: 503, code: "INTERNAL_ERROR", message: "busy" });
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    api.on("GET", "/runtime/ml", view({ state: "restart_required", other_jobs_active: false }));
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    await waitFor(() => expect(restartEngine).toHaveBeenCalledTimes(1));
  } finally { vi.useRealTimers(); }
});
