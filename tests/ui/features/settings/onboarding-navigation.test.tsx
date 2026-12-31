import { beforeEach, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { fx } from "../../support/fixtures";
import { resetStores, settingsApi } from "./settings-support";

beforeEach(resetStores);

it("does not prompt or download when the default models are already installed", async () => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [fx.model({ status: "installed", default: true })] });
  renderApp({ route: "/", api, onboarding: true });
  await waitFor(() => expect(api.calls.some((c) => c.path === "/models")).toBe(true));
  expect(screen.queryByRole("dialog", { name: "Prepare local processing" })).toBeNull();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

it("does not recommend a default model that is unavailable on this computer", async () => {
  const model = fx.model({ model_id: "vieneu", default: true, status: "not_installed", installable: false,
    unavailable_reason: "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  renderApp({ route: "/", api, onboarding: true });
  await waitFor(() => expect(api.calls.some((c) => c.path === "/models")).toBe(true));
  expect(screen.queryByRole("dialog", { name: "Prepare local processing" })).toBeNull();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

it("names the model and its failure reason in the background installation notice", async () => {
  const model = fx.model({ model_id: "broken-model", status: "not_installed", install_job_id: "broken-job" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  const { events } = renderApp({ route: "/", api });
  await screen.findByRole("complementary", { name: "Model installation" });
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  api.on("GET", "/models", { models: [{ ...model, install_job_id: null,
    install_error_code: "MODEL_DOWNLOAD_FAILED", install_error_detail: "The model server returned HTTP 403" }] });
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null,
    job_id: "broken-job", job_revision: 3, state: "failed", step: "failed" }));
  expect(await screen.findByText("broken-model: The model server returned HTTP 403")).toBeVisible();
});

it("rechecks installed models after consent and skips a completed external install", async () => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const model = fx.model({ model_id: "ocr-default", license: "MIT", status: "not_installed" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  const { user } = renderApp({ route: "/", api, onboarding: true });
  const dialog = await screen.findByRole("dialog", { name: "Prepare local processing" });
  api.on("GET", "/models", { models: [{ ...model, status: "installed" }] });
  await user.click(within(dialog).getByRole("button", { name: "Install default models" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

it.each([
  { installed: 1, text: "1 model already installed — ready to use." },
  { installed: 2, text: "2 models already installed — ready to use." },
])("says how many models are already installed, with plural forms ($installed)", async ({ installed, text }) => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const done = Array.from({ length: installed }, (_, i) => fx.model({ model_id: `asr-${i}`, area: "asr", default: true, status: "installed" }));
  const missing = fx.model({ model_id: "ocr-default", license: "MIT", default: true, status: "not_installed", installed_at: null });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [...done, missing] });
  renderApp({ route: "/", api, onboarding: true });
  const dialog = await screen.findByRole("dialog", { name: "Prepare local processing" });
  // getByText matches the element's whole text. Today's code renders "1 models already installed — ready to use."
  expect(within(dialog).getByText(text)).toBeVisible();
});

it("closes the onboarding dialog on Escape and remembers that it was seen", async () => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const model = fx.model({ model_id: "ocr-default", license: "MIT", default: true, status: "not_installed", installed_at: null });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  const { user } = renderApp({ route: "/", api, onboarding: true });
  await screen.findByRole("dialog", { name: "Prepare local processing" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Prepare local processing" })).toBeNull());
  expect(localStorage.getItem("frameflow.model-onboarding.v1")).toBe("seen");
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

it("asks before downloading models and keeps installation visible after navigation", async () => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const model = fx.model({ model_id: "ocr-default", area: "ocr", license: "MIT", status: "not_installed", installed_at: null });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  api.on("POST", "/models/ocr-default/install", () => {
    api.on("GET", "/models", { models: [{ ...model, install_job_id: "install-ocr" }] });
    return { model_id: "ocr-default", status: "installing", job_id: "install-ocr" };
  });
  const { user, events } = renderApp({ route: "/", api, onboarding: true });
  const dialog = await screen.findByRole("dialog", { name: "Prepare local processing" });
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  await user.click(within(dialog).getByRole("button", { name: "Install default models" }));
  expect(await screen.findByRole("complementary", { name: "Model installation" })).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(screen.getByRole("link", { name: "Settings" }));
  expect(await screen.findByRole("heading", { name: "Settings" })).toBeVisible();
  expect(screen.getByRole("complementary", { name: "Model installation" })).toBeVisible();
  await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
  api.on("GET", "/models", { models: [{ ...model, status: "installed", install_job_id: null }] });
  act(() => events.sockets[0].emit({ project_id: null, source_video_id: null, batch_id: null, job_id: "install-ocr", job_revision: 3, state: "completed", step: "Installed", progress: 1 }));
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "Model installation" })).toBeNull());
});

it("opens the General section by default", async () => {
  renderApp({ route: "/settings", api: settingsApi() });
  expect(await screen.findByRole("button", { name: "General" })).toHaveAttribute("aria-pressed", "true");
});

it("loads only opened settings sections and preserves an unsaved provider draft between tabs", async () => {
  const api = settingsApi();
  const { user } = renderApp({ route: "/settings?section=providers", api });
  const provider = await screen.findByRole("group", { name: "Provider llm-test" });
  const model = within(provider).getByLabelText("Model");
  await user.clear(model); await user.type(model, "my-draft-model");
  expect(api.calls.some((c) => c.path === "/tools" || c.path === "/settings/source-credentials")).toBe(false);
  await user.click(screen.getByRole("tab", { name: "Models" }));
  expect(await screen.findByRole("heading", { name: "Models" })).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "Providers" }));
  expect(within(provider).getByLabelText("Model")).toHaveValue("my-draft-model");
});

it("reconciles a missed model completion from the model list without a terminal event", async () => {
  const model = fx.model({ model_id: "missed-background", status: "not_installed", install_job_id: "background-job" });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [model] });
  const initial = api.defer("GET", "/models");
  renderApp({ route: "/", api });
  await waitFor(() => expect(api.calls.some((c) => c.path === "/models")).toBe(true));
  vi.useFakeTimers();
  try {
    await act(async () => { initial.resolve({ models: [model] }); });
    expect(screen.getByRole("complementary", { name: "Model installation" })).toBeVisible();
    api.on("GET", "/models", { models: [{ ...model, status: "installed", install_job_id: null }] });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  }
  finally { vi.useRealTimers(); }
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "Model installation" })).toBeNull());
});

it("collapses and expands the sidebar from one toggle next to the logo", async () => {
  const { user } = renderApp({ route: "/", api: settingsApi().on("GET", "/projects", []) });
  const toggle = screen.getByRole("button", { name: "Collapse sidebar" });
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  await user.click(toggle);
  expect(localStorage.getItem("frameflow.sidebar")).toBe("collapsed");
  expect(screen.queryByRole("button", { name: "Hide sidebar" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Expand sidebar" }));
  expect(localStorage.getItem("frameflow.sidebar")).toBe("expanded");
  expect(screen.getByRole("link", { name: "Projects" })).toBeVisible();
});

it("treats an old hidden sidebar setting as expanded", () => {
  localStorage.setItem("frameflow.sidebar", "hidden");
  renderApp({ route: "/", api: settingsApi().on("GET", "/projects", []) });
  expect(screen.getByRole("button", { name: "Collapse sidebar" })).toBeVisible();
});

it("switches between system, light and dark appearance and remembers it", async () => {
  const { user } = renderApp({ route: "/", api: settingsApi().on("GET", "/projects", []) });
  await user.click(screen.getByRole("radio", { name: "Dark" }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("frameflow.theme")).toBe("dark");
  await user.click(screen.getByRole("radio", { name: "Light" }));
  expect(document.documentElement.dataset.theme).toBe("light");
  await user.click(screen.getByRole("radio", { name: "Match system" }));
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(screen.getByRole("radio", { name: "Match system" })).toHaveAttribute("aria-checked", "true");
});
