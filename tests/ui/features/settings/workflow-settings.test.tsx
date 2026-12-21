import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { connection } from "../ai/fixtures";
import { renderWithApi } from "../../support/render-with-api";
import { settingsApi } from "./settings-support";

const manual = { default_mode: "manual", ai_connection_id: null, max_turns: 40, max_repairs: 5, voice_engine: "vizip" };
const eng = (engine: string, status: string, detail: string | null = null) => ({
  engine, label: engine, model_id: `${engine}-model`, provider_id: `${engine}_local`, status, detail,
});
const ENGINES = { engines: [eng("vizip", "ready"), eng("f5", "ready"), eng("vieneu", "ready")] };

it("refreshes engine readiness after visiting Models and keeps unsaved workflow choices", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("GET", "/voice-engines", { engines: [eng("vizip", "not_installed"), eng("vieneu", "not_installed")] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  await user.selectOptions(await screen.findByLabelText("Engine giọng"), "vieneu");
  expect(screen.getByText("Chưa cài")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Models" }));
  api.on("GET", "/voice-engines", ENGINES);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  expect(await screen.findByText("Sẵn sàng")).toBeVisible();
  expect(screen.getByLabelText("Engine giọng")).toHaveValue("vieneu");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeEnabled();
});

it("refetches engine status when retrying a failed workflow load", async () => {
  const api = settingsApi()
    .fail("GET", "/settings/workflow", { status: 500, code: "INTERNAL", message: "workflow failed" })
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const retry = await screen.findByRole("button", { name: "Try again" });
  api.on("GET", "/settings/workflow", manual).on("GET", "/voice-engines", ENGINES);
  await user.click(retry);
  expect(await screen.findByText("Sẵn sàng")).toBeVisible();
  await waitFor(() => expect(api.calls.filter((c) => c.method === "GET" && c.path === "/voice-engines")).toHaveLength(2));
});

it("requires an AI connection for AI modes and saves the workflow settings", async () => {
  const saved = { default_mode: "ai_auto", ai_connection_id: "c1", max_turns: 40, max_repairs: 5, voice_engine: "vizip" };
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("PUT", "/settings/workflow", saved);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const group = await screen.findByRole("radiogroup", { name: "Chế độ mặc định" });
  expect(group).toBeVisible();
  expect(screen.getByRole("radio", { name: /Manual/ })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: /AI auto/ }));
  const save = screen.getByRole("button", { name: "Save workflow" });
  expect(save).toBeDisabled();
  await user.selectOptions(await screen.findByLabelText("AI connection"), "c1");
  expect(save).toBeEnabled();
  expect(screen.getByLabelText("Lượt tối đa")).toHaveValue(40);
  expect(screen.getByLabelText("Repair tối đa")).toHaveValue(5);
  await user.click(save);
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual(saved);
});

it("treats a saved connection id that no longer exists as unselected", async () => {
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { default_mode: "ai_auto", ai_connection_id: "deleted", max_turns: 40, max_repairs: 5, voice_engine: "vizip" })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  expect(select).toHaveValue("");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeDisabled();
  await user.selectOptions(select, "c1");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeEnabled();
});

it("saves manual mode without a connection and disables Save for out-of-range limits", async () => {
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { ...manual, max_turns: 10 })
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("PUT", "/settings/workflow", manual);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const turns = await screen.findByLabelText("Lượt tối đa");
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

it("puts the mode cards above one row of label → input fields with the help text under its own input", async () => {
  const api = settingsApi()
    .on("GET", "/voice-engines", ENGINES)
    .on("GET", "/settings/workflow", { default_mode: "ai_review", ai_connection_id: null, max_turns: 40, max_repairs: 5, voice_engine: "vizip" })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  const row = select.closest(".workflow-limits")!;
  expect(row).not.toBeNull();
  expect(screen.getByRole("radiogroup", { name: "Chế độ mặc định" }).closest(".workflow-limits")).toBeNull();
  const fields = [select, screen.getByLabelText("Lượt tối đa"), screen.getByLabelText("Repair tối đa")].map((el) => el.closest(".field")!);
  for (const field of fields) {
    expect(field.parentElement).toBe(row);
    expect(field.firstElementChild?.classList.contains("form-label")).toBe(true);
    expect(field.children[1]?.classList.contains("form-input")).toBe(true);
  }
  const help = screen.getByText("Bắt buộc với chế độ AI.");
  expect(help.parentElement).toBe(fields[0]);
  expect(select).toHaveAttribute("aria-describedby", help.id);
});

it("shows engine status and saves the voice engine with the workflow", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("GET", "/voice-engines", { engines: [eng("vizip", "not_installed", "Chưa tải ViZipVoice"), eng("f5", "ready"), eng("vieneu", "unavailable", "Thiếu thư viện")] })
    .on("PUT", "/settings/workflow", { ...manual, voice_engine: "f5" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Engine giọng");
  expect(screen.getAllByRole("option", { name: /ViZipVoice|F5|VieNeu-TTS/ }).map((o) => o.textContent)).toEqual(["ViZipVoice", "F5", "VieNeu-TTS"]);
  expect(select).toHaveValue("vizip");
  expect(screen.getByText("Chưa cài")).toBeVisible();
  expect(screen.getByText("Chưa tải ViZipVoice")).toBeVisible();
  expect(screen.getByRole("link", { name: "Mở Models" })).toHaveAttribute("href", "/settings?section=models");
  await user.selectOptions(select, "f5");
  expect(screen.getByText("Sẵn sàng")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Mở Models" })).toBeNull();
  await user.selectOptions(select, "vieneu");
  expect(screen.getByText("Chưa cài")).toBeVisible();
  expect(screen.getByText("Thiếu thư viện")).toBeVisible();
  await user.selectOptions(select, "f5");
  await user.click(screen.getByRole("button", { name: "Save workflow" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual({ ...manual, voice_engine: "f5" });
});

it("keeps the workflow form usable and saves when GET /voice-engines fails", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" })
    .on("PUT", "/settings/workflow", { ...manual, voice_engine: "vieneu" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Engine giọng");
  expect(await screen.findByText(/Không tải được trạng thái engine giọng/)).toBeVisible();
  expect(screen.queryByText("Sẵn sàng")).toBeNull();
  expect(screen.queryByText("Chưa cài")).toBeNull();
  expect(select).not.toHaveAttribute("aria-describedby");
  expect(screen.getAllByRole("option", { name: /ViZipVoice|F5|VieNeu-TTS/ })).toHaveLength(3);
  await user.selectOptions(select, "vieneu");
  await user.click(screen.getByRole("button", { name: "Save workflow" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual({ ...manual, voice_engine: "vieneu" });
});

it("shows the form without an engine status chip while GET /voice-engines is still loading, then fills it in", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [] });
  const pending = api.defer("GET", "/voice-engines");
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("Engine giọng");
  expect(screen.queryByText("Sẵn sàng")).toBeNull();
  expect(screen.queryByText("Chưa cài")).toBeNull();
  expect(select).not.toHaveAttribute("aria-describedby");
  pending.resolve({ engines: [eng("vizip", "ready"), eng("f5", "ready"), eng("vieneu", "ready")] });
  expect(await screen.findByText("Sẵn sàng")).toBeVisible();
  expect(select).toHaveAttribute("aria-describedby");
});
