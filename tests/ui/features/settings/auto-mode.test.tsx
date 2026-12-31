import { act, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { AutoModePill } from "@/features/settings/AutoModePill";
import { AutoModeSection } from "@/features/settings/AutoModeSection";
import { renderWithApi } from "../../support/render-with-api";
import { resetStores } from "./settings-support";
import { createMockApi } from "../../support/mock-api";
import { ToastViewport } from "@/lib/ui/notifications";
import { SettingsPage } from "@/features/settings/SettingsPage";

beforeEach(resetStores);

const status = {
  settings: { enabled: false, max_concurrent_videos: 3, allow_connection_switch: false, time_limit_hours: 2 },
  counts: { running: 0, queued: 2, waiting_quota: 1, gave_up: 0, needs_human: 1 },
  next_resume_at: null,
  items: [],
  recent_actions: [{ id: "a1", at: "2026-01-01T10:00:00Z", source_id: "s1", project_id: "p1", action: "queued", detail: "Waiting for a worker" }],
};

it("loads Auto mode off by default and saves the full settings payload", async () => {
  const api = createMockApi().on("GET", "/auto-mode", status).on("PUT", "/auto-mode", (body) => ({ ...status, settings: body }));
  const { user } = renderWithApi(<><AutoModeSection /><ToastViewport /></>, api);
  expect(await screen.findByRole("heading", { name: "Auto mode" })).toBeVisible();
  expect(await screen.findByRole("switch", { name: "Enable Auto mode" })).not.toBeChecked();
  const concurrent = screen.getByLabelText("Maximum concurrent videos");
  const hours = screen.getByLabelText("Time limit per video (hours)");
  await user.click(screen.getByRole("switch", { name: "Enable Auto mode" }));
  await user.clear(concurrent);
  await user.type(concurrent, "5");
  await user.clear(hours);
  await user.type(hours, "4");
  await user.click(screen.getByLabelText("Allow switching AI connections"));
  await user.click(screen.getByRole("button", { name: "Save Auto mode" }));
  await waitFor(() => expect(api.calls.find((call) => call.method === "PUT")?.body).toEqual({
    enabled: true, max_concurrent_videos: 5, time_limit_hours: 4, allow_connection_switch: true,
  }));
  expect(await screen.findByText("Auto mode settings saved.")).toBeInTheDocument();
});

it("shows activity counts and links the footer pill to Auto mode settings", async () => {
  const api = createMockApi().on("GET", "/auto-mode", { ...status, settings: { ...status.settings, enabled: true } });
  const { user } = renderWithApi(<><AutoModeSection /><AutoModePill expanded /></>, api);
  expect(await screen.findByText("Waiting for quota")).toBeVisible();
  expect(screen.getByText("Open video")).toHaveAttribute("href", "/projects/p1/sources/s1");
  const pill = await screen.findByRole("link", { name: /Auto mode: On/ });
  expect(pill).toHaveAttribute("href", "/settings?section=auto-mode");
  await user.click(pill);
});

it("rejects values outside the supported limits", async () => {
  const api = createMockApi().on("GET", "/auto-mode", status);
  const { user } = renderWithApi(<AutoModeSection />, api);
  await screen.findByRole("switch", { name: "Enable Auto mode" });
  const concurrent = screen.getByLabelText("Maximum concurrent videos");
  const hours = screen.getByLabelText("Time limit per video (hours)");
  await user.clear(concurrent); await user.type(concurrent, "51");
  await user.clear(hours); await user.type(hours, "0.1");
  expect(screen.getByRole("button", { name: "Save Auto mode" })).toBeDisabled();
  expect(api.calls.some((call) => call.method === "PUT")).toBe(false);
});

it("opens Auto mode directly from its settings URL", async () => {
  renderWithApi(<SettingsPage />, createMockApi().on("GET", "/auto-mode", status), undefined, { route: "/settings?section=auto-mode" });
  expect(await screen.findByRole("switch", { name: "Enable Auto mode" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Auto mode" })).toHaveAttribute("aria-pressed", "true");
});

it("updates the sidebar immediately after saving and ignores an older refresh result", async () => {
  const api = createMockApi().on("GET", "/auto-mode", status).on("PUT", "/auto-mode", (body) => ({ ...status, settings: body }));
  const { user } = renderWithApi(<><AutoModeSection /><AutoModePill expanded /></>, api);
  await screen.findByRole("switch", { name: "Enable Auto mode" });
  expect(await screen.findByRole("link", { name: /Auto mode: Off.*0 running.*2 queued.*1 waiting/ })).toBeVisible();
  const pending = api.defer("GET", "/auto-mode");
  await user.click(screen.getByRole("button", { name: "Refresh Auto mode" }));
  await user.click(screen.getByRole("switch", { name: "Enable Auto mode" }));
  await user.click(screen.getByRole("button", { name: "Save Auto mode" }));
  await screen.findByRole("link", { name: /Auto mode: On/ });
  await act(async () => { pending.resolve(status); });
  expect(screen.getByRole("switch", { name: "Enable Auto mode" })).toBeChecked();
  expect(screen.getByRole("link", { name: /Auto mode: On/ })).toBeVisible();
});

it("shows an unavailable footer and offers retry when loading fails", async () => {
  const api = createMockApi().fail("GET", "/auto-mode", { status: 500, code: "INTERNAL", message: "Unable to read Auto mode" });
  const { user } = renderWithApi(<><AutoModeSection /><AutoModePill expanded /></>, api);
  expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
  expect(await screen.findByRole("link", { name: /Auto mode unavailable/ })).toBeVisible();
  expect(screen.queryByRole("switch")).toBeNull();
  api.on("GET", "/auto-mode", status);
  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("switch", { name: "Enable Auto mode" })).not.toBeChecked();
});

it("preserves unsaved edits while refreshing changed settings", async () => {
  const api = createMockApi().on("GET", "/auto-mode", status);
  const { user } = renderWithApi(<AutoModeSection />, api);
  const concurrent = await screen.findByLabelText("Maximum concurrent videos");
  await user.clear(concurrent); await user.type(concurrent, "7");
  api.on("GET", "/auto-mode", { ...status, settings: { ...status.settings, max_concurrent_videos: 5 } });
  await user.click(screen.getByRole("button", { name: "Refresh Auto mode" }));
  await waitFor(() => expect(api.calls.filter((call) => call.method === "GET")).toHaveLength(2));
  expect(screen.getByLabelText("Maximum concurrent videos")).toHaveValue(7);
  expect(screen.getByRole("button", { name: "Save Auto mode" })).toBeEnabled();
});

it("reports missing attention details instead of hiding videos with positive counts", async () => {
  renderWithApi(<AutoModeSection />, createMockApi().on("GET", "/auto-mode", status));
  expect(await screen.findByText("Some videos need attention, but their details are not available yet.")).toBeVisible();
});

it("handles a malformed successful response as an unavailable resource", async () => {
  renderWithApi(<><AutoModeSection /><AutoModePill expanded /></>, createMockApi().on("GET", "/auto-mode", null));
  expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
  expect(await screen.findByRole("link", { name: /Auto mode unavailable/ })).toBeVisible();
});

it("shows actionable attention items with source links", async () => {
  renderWithApi(<AutoModeSection />, createMockApi().on("GET", "/auto-mode", { ...status,
    recent_actions: [], items: [{ id: "s2", source_id: "s2", project_id: "p2", state: "gave_up", detail: "Automatic retry time limit reached", started_at: "2026-01-01T10:00:00Z", next_attempt_at: null }],
  }));
  expect(await screen.findByText("Automatic retry time limit reached")).toBeVisible();
  expect(screen.getByRole("link", { name: "Open video" })).toHaveAttribute("href", "/projects/p2/sources/s2");
  expect(screen.queryByText("Some videos need attention, but their details are not available yet.")).toBeNull();
});
