import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { connection } from "../ai/fixtures";
import { renderWithApi } from "../../support/render-with-api";
import { alertDialogNode, holdClosingAlertDialogs, settingsApi } from "./settings-support";

it("creates Gemini settings, stores a key separately, and displays probe capabilities", async () => {
  const saved = connection();
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const withKey = connection({ key_present: true, revision: 2, probe_detail: "Select OpenAI-compatible Chat Completions for this /v1 gateway." });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("POST", AI_CONNECTIONS, saved)
    .on("PUT", `${path}/credential`, withKey)
    .on("POST", `${path}/probe`, { ...withKey, probe_status: "ok", capabilities: { text: true, tools: true, audio: null, image: false } });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await user.click(await screen.findByRole("button", { name: "Add Gemini connection" }));
  const form = within(screen.getByRole("group", { name: "New AI connection" }));
  expect(form.getByLabelText("Protocol")).toHaveValue("gemini_native");
  expect(form.getByLabelText("Base URL")).toHaveValue(saved.base_url);
  await user.type(form.getByLabelText("Model ID"), saved.model);
  await user.click(form.getByRole("button", { name: "Create connection" }));
  expect(api.calls.find((c) => c.method === "POST" && c.path === AI_CONNECTIONS)?.body).toEqual({
    label: "Gemini", provider: "gemini", protocol: "gemini_native", base_url: saved.base_url, model: saved.model, timeout_s: 60,
  });

  const card = () => within(screen.getByRole("group", { name: "Gemini" }));
  const keyInput = card().getByLabelText("API key");
  expect(keyInput).toHaveAttribute("type", "password");
  await user.type(keyInput, "fake-test-only");
  await user.click(screen.getByRole("button", { name: "Save key" }));
  expect(await card().findByText("Key saved")).toBeVisible();
  expect(card().getByLabelText("API key")).toHaveValue("");
  expect(api.calls.find((c) => c.path === `${path}/credential`)?.body).toEqual({ api_key: "fake-test-only", expected_revision: 1 });
  expect(Object.values(localStorage).join(" ")).not.toContain("fake-test-only");

  await user.click(screen.getByRole("button", { name: "Check connection" }));
  expect(await screen.findByText("Probe passed")).toBeVisible();
  const capabilities = screen.getByLabelText("Model capabilities");
  const state = (name: string) => within(capabilities).getByText(name, { selector: "dt" }).nextElementSibling;
  expect(state("Image input")).toHaveTextContent("Unavailable");
  expect(state("Audio input")).toHaveTextContent("Unverified");
  expect(state("Text")).toHaveTextContent("Supported");
});

it("shows a safe provider hint after a failed probe", async () => {
  const saved = connection({ key_present: true });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("POST", `${AI_CONNECTIONS}/${saved.id}/probe`, { ...saved, probe_status: "failed", probe_detail: "Select OpenAI-compatible Chat Completions for this /v1 gateway." });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await user.click(await screen.findByRole("button", { name: "Check connection" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("OpenAI-compatible Chat Completions");
});

it("uses the selected model and current revision when saving an existing connection", async () => {
  const saved = connection({ revision: 4 });
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("GET", `${path}/models`, { models: [{ id: "discovered", label: "Discovered" }] })
    .on("PUT", path, connection({ revision: 5, model: "discovered" }));
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await user.click(await screen.findByRole("button", { name: "List models" }));
  await user.selectOptions(await screen.findByLabelText("Discovered models"), "discovered");
  expect(screen.getByLabelText("Model ID")).toHaveValue("discovered");
  await user.click(screen.getByRole("button", { name: "Save connection" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === path)?.body).toMatchObject({ expected_revision: 4, model: "discovered" });
  expect(await screen.findByRole("button", { name: "Save connection" })).toBeDisabled();
});

it("keeps the delete-key copy while the confirmation closes after a failed delete", async () => {
  // A failed delete keeps the card mounted; a successful one bumps the revision, which remounts the card and drops the dialog.
  holdClosingAlertDialogs();
  const saved = connection({ key_present: true });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .fail("PUT", `${AI_CONNECTIONS}/${saved.id}/credential`, { status: 500, code: "INTERNAL", message: "keychain locked" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await user.click(await screen.findByRole("button", { name: "Delete key" }));
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete key" }));
  await waitFor(() => expect(alertDialogNode()).toHaveAttribute("data-state", "closed"));
  const closing = alertDialogNode();
  expect(closing).toHaveTextContent("Delete API key");
  expect(closing).toHaveTextContent(`Delete the stored API key for ${saved.label}?`);
  expect(closing).not.toHaveTextContent("Remove");
});
