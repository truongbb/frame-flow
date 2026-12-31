import { ToastViewport } from "@/lib/ui/notifications";
import { screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { aiSetupBlocker } from "@/features/ai/use-ai-setup";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { connection } from "../ai/fixtures";
import { renderApp } from "../../support/render-app";
import { renderWithApi } from "../../support/render-with-api";
import { resetStores, settingsApi } from "./settings-support";

beforeEach(resetStores);

const manual = { ai_connection_id: "c1", max_turns: 40, max_repairs: 5, voice_engine: "vizip" };
const eng = (engine: string, status: string, detail: string | null = null) => ({
  engine, label: engine, model_id: `${engine}-model`, provider_id: `${engine}_local`, status, detail,
});
const ENGINES = { engines: [eng("vizip", "ready"), eng("f5", "ready"), eng("vieneu", "ready")] };

it("refreshes engine readiness after visiting Models and keeps unsaved workflow choices", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("GET", "/voice-engines", { engines: [eng("vizip", "not_installed"), eng("vieneu", "not_installed")] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  await user.selectOptions(await screen.findByLabelText("Voice engine"), "vieneu");
  expect(screen.getByText("Not installed")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Providers & models" }));
  await user.click(screen.getByRole("tab", { name: "Models" }));
  api.on("GET", "/voice-engines", ENGINES);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  expect(await screen.findByText("Ready")).toBeVisible();
  expect(screen.getByLabelText("Voice engine")).toHaveValue("vieneu");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeEnabled();
});

it("refetches engine status when retrying a failed workflow load", async () => {
  const api = settingsApi()
    .fail("GET", "/settings/workflow", { status: 500, code: "INTERNAL", message: "workflow failed" })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const retry = await screen.findByRole("button", { name: "Retry" });
  api.on("GET", "/settings/workflow", manual).on("GET", "/voice-engines", ENGINES);
  await user.click(retry);
  expect(await screen.findByText("Ready")).toBeVisible();
  await waitFor(() => expect(api.calls.filter((c) => c.method === "GET" && c.path === "/voice-engines")).toHaveLength(2));
});

it("saves AI auto workflow settings", async () => {
  const saved = { ai_connection_id: "c1", max_turns: 40, max_repairs: 5, voice_engine: "vizip" };
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { ...manual, ai_connection_id: null })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("PUT", "/settings/workflow", saved);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  await screen.findByLabelText("AI connection");
  expect(screen.queryByRole("radiogroup", { name: "Default mode" })).toBeNull();
  const save = screen.getByRole("button", { name: "Save workflow" });
  expect(save).toBeDisabled();
  await user.selectOptions(await screen.findByLabelText("AI connection"), "c1");
  expect(save).toBeEnabled();
  expect(screen.getByLabelText("Max turns")).toHaveValue(40);
  expect(screen.getByLabelText("Max repairs")).toHaveValue(5);
  await user.click(save);
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual(saved);
});

it("treats a saved connection id that no longer exists as unselected", async () => {
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { ai_connection_id: "deleted", max_turns: 40, max_repairs: 5, voice_engine: "vizip" })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  expect(select).toHaveValue("");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeDisabled();
  await user.selectOptions(select, "c1");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeEnabled();
});

it("shows the AI fields in Manual for show=ai, and disables Save for out-of-range limits", async () => {
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { ...manual, max_turns: 10 })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("PUT", "/settings/workflow", manual);
  const { user } = renderApp({ route: "/settings?section=workflow&show=ai", api });
  expect(await screen.findByLabelText("AI connection")).toBeVisible();
  const turns = await screen.findByLabelText("Max turns");
  const save = screen.getByRole("button", { name: "Save workflow" });
  expect(save).toBeDisabled();
  await user.clear(turns);
  await user.type(turns, "300");
  expect(save).toBeDisabled();
  await user.clear(turns);
  await user.type(turns, "40");
  expect(save).toBeEnabled();
  await user.click(save);
  expect(api.calls.find((c) => c.method === "PUT")?.body).toEqual(manual);
});

it("shows engine status and saves the voice engine with the workflow", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("GET", "/voice-engines", { engines: [eng("vizip", "not_installed", "Chưa tải ViZipVoice"), eng("f5", "ready"), eng("vieneu", "unavailable", "Thiếu thư viện")] })
    .on("PUT", "/settings/workflow", { ...manual, voice_engine: "f5" });
  const { user } = renderWithApi(<><SettingsPage /><ToastViewport /></>, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Voice engine");
  expect(screen.getAllByRole("option", { name: /ViZipVoice|F5|VieNeu-TTS/ }).map((o) => o.textContent)).toEqual(["ViZipVoice", "F5", "VieNeu-TTS"]);
  expect(select).toHaveValue("vizip");
  expect(screen.getByText("Not installed")).toBeVisible();
  expect(screen.getByText("Chưa tải ViZipVoice")).toBeVisible();
  expect(screen.getByRole("link", { name: "Open Models" })).toHaveAttribute("href", "/settings?section=models");
  await user.selectOptions(select, "f5");
  expect(screen.getByText("Ready")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Open Models" })).toBeNull();
  await user.selectOptions(select, "vieneu");
  expect(screen.getByText("Not installed")).toBeVisible();
  expect(screen.getByText("Thiếu thư viện")).toBeVisible();
  await user.selectOptions(select, "f5");
  await user.click(screen.getByRole("button", { name: "Save workflow" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual({ ...manual, voice_engine: "f5" });
  expect(await screen.findByText("Default processing saved.")).toBeInTheDocument();
});

it("keeps the workflow form usable and saves when GET /voice-engines fails", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" })
    .on("PUT", "/settings/workflow", { ...manual, voice_engine: "vieneu" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Voice engine");
  expect(await screen.findByText(/Could not load the voice engine status/)).toBeVisible();
  expect(screen.queryByText("Ready")).toBeNull();
  expect(screen.queryByText("Not installed")).toBeNull();
  expect(select).not.toHaveAttribute("aria-describedby");
  expect(screen.getAllByRole("option", { name: /ViZipVoice|F5|VieNeu-TTS/ })).toHaveLength(3);
  await user.selectOptions(select, "vieneu");
  await user.click(screen.getByRole("button", { name: "Save workflow" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual({ ...manual, voice_engine: "vieneu" });
});

it("shows the form without an engine status chip while GET /voice-engines is still loading, then fills it in", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const pending = api.defer("GET", "/voice-engines");
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Voice engine");
  expect(screen.queryByText("Ready")).toBeNull();
  expect(screen.queryByText("Not installed")).toBeNull();
  expect(select).not.toHaveAttribute("aria-describedby");
  pending.resolve({ engines: [eng("vizip", "ready"), eng("f5", "ready"), eng("vieneu", "ready")] });
  expect(await screen.findByText("Ready")).toBeVisible();
  expect(select).toHaveAttribute("aria-describedby");
});

it("puts the engine status beside the Voice engine label, outside its accessible name", async () => {
  const api = settingsApi().on("GET", "/voice-engines", ENGINES).on("GET", "/settings/workflow", manual).on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const label = await screen.findByText("Voice engine", { selector: "label" });
  const ready = await screen.findByText("Ready");
  expect(label.parentElement).toContainElement(ready);
  expect(label).not.toContainElement(ready);
  expect(screen.getByLabelText("Voice engine")).toHaveAccessibleName("Voice engine");
});

it("does not offer a turned-off connection, and says so while it is still the saved choice", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [
      connection({ id: "c1", label: "Gemini", enabled: false }),
      connection({ id: "c2", label: "Backup", enabled: true }),
      connection({ id: "c3", label: "Spare", enabled: false }),
    ] })
    .on("GET", "/voice-engines", ENGINES);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  expect(select).toHaveValue("c1");
  expect(select).toHaveAccessibleDescription(/This connection is turned off/);
  expect(screen.getByRole("option", { name: "Gemini · gemini-test (off)" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: /Spare/ })).toBeNull();
  await user.selectOptions(select, "c2");
  expect(select).not.toHaveAccessibleDescription(/turned off/);
  expect(screen.queryByRole("option", { name: /Gemini/ })).toBeNull();
});

it("blocks an AI start while the workflow connection is turned off", () => {
  const settings = { ...manual, voice_engine: "vizip" as const };
  expect(aiSetupBlocker({ settings, connection: connection({ enabled: false }) })).toBe("studio.ai.setup.disabled");
  expect(aiSetupBlocker({ settings, connection: connection({ enabled: true }) })).toBeNull();
  expect(aiSetupBlocker({ settings, connection: connection() })).toBeNull(); // older engines: on
});
