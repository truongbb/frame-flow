import { ToastViewport } from "@/lib/ui/notifications";
import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { translateIn } from "@/i18n";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { connection } from "../ai/fixtures";
import { renderWithApi } from "../../support/render-with-api";
import { alertDialogNode, holdClosingAlertDialogs, settingsApi } from "./settings-support";

const open = async (user: ReturnType<typeof renderWithApi>["user"]) => user.click(screen.getByRole("button", { name: "AI Connections" }));
const addFrom = async (user: ReturnType<typeof renderWithApi>["user"], preset: string) => {
  await user.click(await screen.findByRole("button", { name: "Add connection" }));
  await user.click(await screen.findByRole("menuitem", { name: preset }));
  return within(await screen.findByRole("group", { name: "New AI connection" }));
};
/** Saved connections with a key start collapsed: open one to reach its form. */
const expand = async (user: ReturnType<typeof renderWithApi>["user"], name: string) => user.click(await screen.findByRole("button", { name: `Expand ${name}` }));
const enterModel = async (user: ReturnType<typeof renderWithApi>["user"], form: ReturnType<typeof within>, model: string) => {
  await user.selectOptions(form.getByLabelText("Model"), "Enter another ID…");
  await user.clear(form.getByLabelText("Model"));
  await user.type(form.getByLabelText("Model"), model);
};

it("creates a connection with its key in one step, then displays probe capabilities", async () => {
  const saved = connection();
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const withKey = connection({ key_present: true, key_hint: "fake••••only", revision: 2 });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("POST", AI_CONNECTIONS, saved)
    .on("PUT", `${path}/credential`, withKey)
    .on("POST", `${path}/probe`, { ...withKey, probe_status: "ok", capabilities: { text: true, tools: true, audio: null, image: false } });
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  const form = await addFrom(user, "Gemini");
  expect(form.getByLabelText("Protocol")).toHaveValue("gemini_native");
  expect(form.getByLabelText("Base URL")).toHaveValue(saved.base_url);
  const keyInput = form.getByLabelText("API key");
  expect(keyInput).toHaveAttribute("type", "password");
  await user.type(keyInput, "fake-test-only");
  await enterModel(user, form, saved.model);
  await user.click(form.getByRole("button", { name: "Create connection" }));

  const card = within(await screen.findByRole("group", { name: "Gemini" }));
  expect(card.getByText("Key saved")).toBeVisible();
  expect(card.getByText("fake••••only")).toBeVisible();
  expect(api.calls.find((c) => c.method === "POST" && c.path === AI_CONNECTIONS)?.body).toEqual({
    label: "Gemini", provider: "gemini", protocol: "gemini_native", base_url: saved.base_url, model: saved.model, timeout_s: 60,
  });
  expect(api.calls.find((c) => c.path === `${path}/credential`)?.body).toEqual({ api_key: "fake-test-only", expected_revision: 1 });
  expect(Object.values(localStorage).join(" ")).not.toContain("fake-test-only");
  expect(document.body.innerHTML).not.toContain("fake-test-only");

  // The help and the results stay folded away until a check runs.
  expect(screen.queryByLabelText("Model capabilities")).toBeNull();
  await user.click(card.getByRole("button", { name: "Run connection check" }));
  expect(await screen.findByText("Probe passed")).toBeVisible();
  expect(card.getByRole("button", { name: "Check connection" })).toHaveAttribute("aria-expanded", "true");
  const capabilities = screen.getByLabelText("Model capabilities");
  const state = (name: string) => within(capabilities).getByText(name, { selector: "dt" }).nextElementSibling;
  expect(state("Image input")).toHaveTextContent("Unavailable");
  expect(state("Audio input")).toHaveTextContent("Unverified");
  expect(state("Text")).toHaveTextContent("Supported");
});

it("keeps the created connection and shows the error when its key cannot be saved", async () => {
  const saved = connection();
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [] }).on("POST", AI_CONNECTIONS, saved)
    .fail("PUT", `${AI_CONNECTIONS}/${saved.id}/credential`, { status: 500, code: "INTERNAL_ERROR", message: "keychain locked" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  const form = await addFrom(user, "Gemini");
  await user.type(form.getByLabelText("API key"), "fake-test-only");
  await enterModel(user, form, saved.model);
  await user.click(form.getByRole("button", { name: "Create connection" }));
  const card = within(await screen.findByRole("group", { name: "Gemini" }));
  expect(card.getByRole("alert")).toHaveTextContent(translateIn("en", "settings.aiConnections.key.failed"));
  expect(card.getByText("No API key yet.")).toBeVisible();
  expect(card.getByRole("button", { name: "Add API key" })).toBeEnabled();
  expect(screen.queryByRole("group", { name: "New AI connection" })).toBeNull();
});

it.each([
  ["Gemini", "Gemini", "gemini_native", "https://generativelanguage.googleapis.com/v1beta"],
  ["OpenAI", "OpenAI", "openai_chat_completions", "https://api.openai.com/v1"],
  ["Anthropic", "Anthropic", "anthropic_messages", "https://api.anthropic.com/v1"],
  ["Other OpenAI-compatible service", "", "openai_chat_completions", ""],
])("starts a new connection from the %s preset", async (preset, name, protocol, url) => {
  const { user } = renderWithApi(<SettingsPage />, settingsApi().on("GET", AI_CONNECTIONS, { connections: [] }));
  await open(user);
  const form = await addFrom(user, preset);
  expect(form.getByLabelText("Connection name")).toHaveValue(name);
  expect(form.getByLabelText("Protocol")).toHaveValue(protocol);
  expect(form.getByLabelText("Base URL")).toHaveValue(url);
});

it("swaps a standard address with the protocol in every direction, and leaves a gateway address alone", async () => {
  const { user } = renderWithApi(<SettingsPage />, settingsApi().on("GET", AI_CONNECTIONS, { connections: [] }));
  await open(user);
  const form = await addFrom(user, "Gemini");
  const url = form.getByLabelText("Base URL");
  const protocol = (value: string) => user.selectOptions(form.getByLabelText("Protocol"), value);
  await protocol("anthropic_messages");
  expect(url).toHaveValue("https://api.anthropic.com/v1");
  await protocol("openai_chat_completions");
  expect(url).toHaveValue("https://generativelanguage.googleapis.com/v1beta/openai");
  await protocol("gemini_native");
  expect(url).toHaveValue("https://generativelanguage.googleapis.com/v1beta");
  await user.clear(url);
  await user.type(url, "https://gateway.test/v1");
  await protocol("anthropic_messages");
  expect(url).toHaveValue("https://gateway.test/v1");
});

it("lists the models of an unsaved connection with the typed key", async () => {
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [] })
    .on("POST", `${AI_CONNECTIONS}/models`, { models: [{ id: "gpt-a", label: "GPT A" }, { id: "gpt-b", label: "gpt-b" }] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  const form = await addFrom(user, "OpenAI");
  await user.type(form.getByLabelText("API key"), "fake-test-only");
  await user.click(form.getByRole("button", { name: "Load the model list" }));
  await user.selectOptions(await waitFor(() => { form.getByRole("option", { name: "GPT A (gpt-a)" }); return form.getByLabelText("Model"); }), "gpt-b");
  expect(form.getByLabelText("Model")).toHaveValue("gpt-b");
  expect(form.getByLabelText("API key")).toHaveValue("fake-test-only"); // still needed to create the connection
  expect(api.calls.find((c) => c.path === `${AI_CONNECTIONS}/models`)?.body).toEqual({
    protocol: "openai_chat_completions", base_url: "https://api.openai.com/v1", timeout_s: 60, api_key: "fake-test-only",
  });
});

it("never uses the stored key for a changed address", async () => {
  const saved = connection({ key_present: true });
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const moved = connection({ base_url: "https://gateway.test/v1", revision: 2, key_present: false });
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("POST", `${AI_CONNECTIONS}/models`, { models: [] })
    .on("PUT", path, moved)
    .on("PUT", `${path}/credential`, { ...moved, revision: 3, key_present: true });
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  await expand(user, "Gemini");
  const card = within(await screen.findByRole("group", { name: "Gemini" }));
  await user.clear(card.getByLabelText("Base URL"));
  await user.type(card.getByLabelText("Base URL"), "https://gateway.test/v1");
  await user.click(card.getByRole("button", { name: "Load the model list" }));
  expect(await card.findByText(/returned no models/)).toBeVisible();
  expect(api.calls.some((c) => c.path === `${path}/models`)).toBe(false);
  expect(api.calls.find((c) => c.path === `${AI_CONNECTIONS}/models`)?.body).toEqual({ protocol: "gemini_native", base_url: "https://gateway.test/v1", timeout_s: 60 });
  expect(card.getByLabelText("API key")).toHaveAccessibleDescription(/belongs to the old endpoint/);
  await user.type(card.getByLabelText("API key"), "new-endpoint-key");
  await user.click(card.getByRole("button", { name: "Save connection" }));
  await waitFor(() => expect(api.calls.find((c) => c.path === `${path}/credential`)?.body).toEqual({ api_key: "new-endpoint-key", expected_revision: 2 }));
});

it("replaces the stored key from its row", async () => {
  const saved = connection({ key_present: true });
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("PUT", `${path}/credential`, connection({ key_present: true, key_hint: "sk-K••••3xXA", revision: 2 }));
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  await expand(user, "Gemini");
  const row = await screen.findByRole("group", { name: "API key of this connection" });
  expect(row).toHaveTextContent("Gemini key••••••••"); // no hint from the engine
  expect(screen.queryByLabelText("API key")).toBeNull();
  await user.click(within(row).getByRole("button", { name: "Replace key" }));
  await user.type(screen.getByLabelText("API key"), "fake-test-only");
  await user.click(screen.getByRole("button", { name: "Save key" }));
  expect(await screen.findByText("sk-K••••3xXA")).toBeVisible();
  expect(screen.queryByLabelText("API key")).toBeNull();
  expect(api.calls.find((c) => c.path === `${path}/credential`)?.body).toEqual({ api_key: "fake-test-only", expected_revision: 1 });
});

it("shows a safe provider hint after a failed probe", async () => {
  const saved = connection({ key_present: true });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("POST", `${AI_CONNECTIONS}/${saved.id}/probe`, { ...saved, probe_status: "failed", probe_detail: "Select OpenAI-compatible Chat Completions for this /v1 gateway." });
  const { user } = renderWithApi(<><SettingsPage /><ToastViewport /></>, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await user.click(await screen.findByRole("button", { name: "Run connection check" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("OpenAI-compatible Chat Completions");
  expect(screen.getByText(/^“.+” could not be used: Select OpenAI-compatible/)).toBeInTheDocument();
});

it("uses the selected model and current revision when saving an existing connection", async () => {
  const saved = connection({ revision: 4 });
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("GET", `${path}/models`, { models: [{ id: "discovered", label: "Discovered" }] })
    .on("PUT", path, connection({ revision: 5, model: "discovered" }));
  const { user } = renderWithApi(<><SettingsPage /><ToastViewport /></>, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  const card = within(await screen.findByRole("group", { name: saved.label }));
  expect(card.getByLabelText("Model")).toHaveValue(saved.model); // the saved model, before any list is loaded
  await user.click(screen.getByRole("button", { name: "Load the model list" }));
  await screen.findByRole("option", { name: "Discovered (discovered)" });
  await user.selectOptions(card.getByLabelText("Model"), "discovered");
  expect(card.getByLabelText("Model")).toHaveValue("discovered");
  await user.click(screen.getByRole("button", { name: "Save connection" }));
  expect(api.calls.find((c) => c.method === "PUT" && c.path === path)?.body).toMatchObject({ expected_revision: 4, model: "discovered" });
  expect(await screen.findByRole("button", { name: "Save connection" })).toBeDisabled();
  expect(await screen.findByText(`AI connection “${saved.label}” saved.`)).toBeInTheDocument();
});

it("keeps the delete-key copy while the confirmation closes after a failed delete", async () => {
  // A failed delete keeps the card mounted; a successful one bumps the revision, which remounts the card and drops the dialog.
  holdClosingAlertDialogs();
  const saved = connection({ key_present: true });
  const api = settingsApi()
    .on("GET", AI_CONNECTIONS, { connections: [saved] })
    .fail("DELETE", `${AI_CONNECTIONS}/${saved.id}/credential?expected_revision=${saved.revision}`, { status: 500, code: "INTERNAL_ERROR", message: "keychain locked" });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  await expand(user, saved.label);
  await user.click(await screen.findByRole("button", { name: "Delete key" }));
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete key" }));
  await waitFor(() => expect(alertDialogNode()).toHaveAttribute("data-state", "closed"));
  // The intended engine failure on the real DELETE route, not an unmocked one (the held dialog hides the page from a11y queries).
  expect(api.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual([`${AI_CONNECTIONS}/${saved.id}/credential?expected_revision=${saved.revision}`]);
  const failure = await screen.findByRole("alert", { hidden: true });
  expect(failure).toHaveTextContent(translateIn("en", "errors.INTERNAL_ERROR"));
  expect(failure).toHaveTextContent(translateIn("en", "settings.aiConnections.key.failed"));
  const closing = alertDialogNode();
  expect(closing).toHaveTextContent("Delete API key");
  expect(closing).toHaveTextContent(`Delete the stored API key for ${saved.label}?`);
  expect(closing).not.toHaveTextContent("Remove");
});

it("shows an unknown probe status as received instead of crashing", async () => {
  const saved = connection({ probe_status: "quota_exceeded" as never });
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [saved] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "AI Connections" }));
  const card = within(await screen.findByRole("group", { name: saved.label }));
  expect(card.getByText("quota_exceeded")).toBeVisible();
});

it("folds saved connections into an overview and keeps a draft while folded", async () => {
  const ready = connection({ key_present: true, probe_status: "ok" });
  const noKey = connection({ id: "connection-2", label: "OpenAI", provider: "openai", protocol: "openai_chat_completions", base_url: "https://api.openai.com/v1", model: "gpt-test" });
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [ready, noKey] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  const readyCard = within(await screen.findByRole("group", { name: "Gemini" }));
  const noKeyCard = within(screen.getByRole("group", { name: "OpenAI" }));
  // A ready connection starts folded, one that still needs its key starts open.
  expect(readyCard.getByRole("button", { name: "Expand Gemini" })).toHaveAttribute("aria-expanded", "false");
  expect(readyCard.queryByRole("textbox", { name: "Connection name" })).toBeNull();
  expect(readyCard.getByText("gemini-test", { selector: "span" })).toBeVisible();
  expect(readyCard.getByRole("switch", { name: "Use connection Gemini" })).toBeChecked();
  expect(noKeyCard.getByRole("button", { name: "Collapse OpenAI" })).toHaveAttribute("aria-expanded", "true");
  expect(noKeyCard.getByRole("textbox", { name: "Connection name" })).toBeVisible();

  await user.click(readyCard.getByRole("button", { name: "Expand Gemini" }));
  await user.clear(readyCard.getByRole("textbox", { name: "Connection name" }));
  await user.type(readyCard.getByRole("textbox", { name: "Connection name" }), "Gemini draft");
  await user.click(readyCard.getByRole("button", { name: "Collapse Gemini" }));
  expect(readyCard.queryByRole("textbox", { name: "Connection name" })).toBeNull();
  expect(readyCard.getByText("Unsaved changes")).toBeVisible();
  await user.click(readyCard.getByRole("button", { name: "Expand Gemini" }));
  expect(readyCard.getByRole("textbox", { name: "Connection name" })).toHaveValue("Gemini draft");

  await user.click(screen.getByRole("button", { name: "Collapse all" }));
  expect(screen.queryByRole("textbox", { name: "Connection name" })).toBeNull();
  expect(screen.getByRole("button", { name: "Collapse all" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Expand all" }));
  expect(screen.getAllByRole("textbox", { name: "Connection name" })).toHaveLength(2);
  expect(readyCard.getByRole("textbox", { name: "Connection name" })).toHaveValue("Gemini draft");
  expect(api.calls.filter((c) => c.method !== "GET")).toEqual([]);
});

it("turns a connection off and on from its folded row without a revision", async () => {
  const saved = connection({ key_present: true, probe_status: "ok", revision: 3 });
  const path = `${AI_CONNECTIONS}/${saved.id}/enabled`;
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("PUT", path, { ...saved, enabled: false });
  const { user } = renderWithApi(<><SettingsPage /><ToastViewport /></>, api);
  await open(user);
  const card = within(await screen.findByRole("group", { name: "Gemini" }));
  await user.click(card.getByRole("switch", { name: "Use connection Gemini" }));
  await waitFor(() => expect(card.getByRole("switch", { name: "Use connection Gemini" })).not.toBeChecked());
  expect(api.calls.find((c) => c.method === "PUT" && c.path === path)?.body).toEqual({ enabled: false });
  expect(card.getByText(/Off: not used for new AI runs/)).toBeVisible();
  expect(await screen.findByText(/turned off\. New AI runs will not use it/)).toBeInTheDocument();
  // Still folded: the switch is not a configuration edit.
  expect(card.getByRole("button", { name: "Expand Gemini" })).toBeInTheDocument();

  api.on("PUT", path, { ...saved, enabled: true });
  await user.click(card.getByRole("switch", { name: "Use connection Gemini" }));
  await waitFor(() => expect(card.getByRole("switch", { name: "Use connection Gemini" })).toBeChecked());
  expect(api.calls.filter((c) => c.path === path).map((c) => c.body)).toEqual([{ enabled: false }, { enabled: true }]);
});

it("keeps a card open after its first key is saved", async () => {
  const saved = connection();
  const path = `${AI_CONNECTIONS}/${saved.id}`;
  const api = settingsApi().on("GET", AI_CONNECTIONS, { connections: [saved] })
    .on("PUT", `${path}/credential`, connection({ key_present: true, key_hint: "sk-K••••3xXA", revision: 2 }));
  const { user } = renderWithApi(<SettingsPage />, api);
  await open(user);
  const row = await screen.findByRole("group", { name: "API key of this connection" });
  await user.click(within(row).getByRole("button", { name: "Add API key" }));
  await user.type(screen.getByLabelText("API key"), "fake-test-only");
  await user.click(screen.getByRole("button", { name: "Save key" }));
  expect(await screen.findByText("sk-K••••3xXA")).toBeVisible();
  expect(screen.getByRole("button", { name: "Collapse Gemini" })).toHaveAttribute("aria-expanded", "true");
});
