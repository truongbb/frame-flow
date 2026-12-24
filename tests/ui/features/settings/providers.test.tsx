import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { rowsFromResponse, toProviderSettingsPut, validateProviderRows } from "@/features/settings/provider-form";
import type { ProviderSettingsPut } from "@/lib/api/types";
import { LanguageSwitch } from "@/components/app/LanguageSwitch";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { WORKFLOW_MODES } from "@/features/settings/workflow-modes";
import { setActiveLocale, translateIn } from "@/i18n";
import { alertDialogNode, card, holdClosingAlertDialogs, resetStores, settingsApi } from "./settings-support";

beforeEach(resetStores);
const ROUTE = "/settings";
const SECRET = "sk-test-123";
const lastPut = (api: ReturnType<typeof settingsApi>, path: string) => api.calls.filter((c) => c.method === "PUT" && c.path === path).at(-1)?.body;

describe("providers settings", () => {
  it("provider key input is cleared after save and never persisted", async () => {
    const api = settingsApi()
      .on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "azure-tts", role: "tts", key_present: false })] })
      .on("PUT", "/settings/providers/azure-tts/credential", { provider_id: "azure-tts", key_present: true });
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("azure-tts");
    expect(within(group).getByText("No key")).toBeVisible();
    const input = within(group).getByLabelText("API key for azure-tts");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "off");
    await user.type(input, SECRET);
    await user.click(within(group).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(group).getByText("Key saved")).toBeVisible());
    expect(lastPut(api, "/settings/providers/azure-tts/credential")).toEqual({ value: SECRET });
    expect(input).toHaveValue("");
    expect(JSON.stringify(localStorage)).not.toContain(SECRET);
    expect(JSON.stringify(useSyncStore.getState())).not.toContain(SECRET);
    // `api` is the mock transport, which records request bodies by design; the rest of the store must not hold the key.
    expect(JSON.stringify({ ...useConnectionStore.getState(), api: null })).not.toContain(SECRET);
    expect(JSON.stringify(useProjectStore.getState())).not.toContain(SECRET);
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("clears the key input even when saving fails", async () => {
    const api = settingsApi().fail("PUT", "/settings/providers/llm-test/credential", { status: 422, code: "VALIDATION_FAILED", message: "Check the highlighted fields" });
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("llm-test");
    const input = within(group).getByLabelText("API key for llm-test");
    await user.type(input, SECRET);
    await user.click(within(group).getByRole("button", { name: "Save key" }));
    expect(await within(group).findByRole("alert")).toHaveTextContent("Check the highlighted fields");
    expect(input).toHaveValue("");
    expect(within(group).getByText("Key saved")).toBeVisible(); // unchanged key_present
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("confirms before deleting a provider key", async () => {
    const api = settingsApi().on("DELETE", "/settings/providers/llm-test/credential", { provider_id: "llm-test", key_present: false });
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("llm-test");
    await user.click(within(group).getByRole("button", { name: "Delete key" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Delete the stored key for llm-test?");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Delete key" }));
    await waitFor(() => expect(within(group).getByText("No key")).toBeVisible());
    expect(api.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual(["/settings/providers/llm-test/credential"]);
    expect(within(group).queryByRole("button", { name: "Delete key" })).toBeNull();
  });

  it("puts the full provider list with exact ProviderSettingsItem fields", async () => {
    const response = fx.providers({ providers: [] });
    response.providers = [
      fx.providerView({ options: { effort: "high" }, capabilities: { option_keys: ["effort"] } }),
      fx.providers().providers[1],
    ];
    const api = settingsApi().on("GET", "/settings/providers", response).on("PUT", "/settings/providers", response);
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("llm-test");
    expect(within(group).getByLabelText("Effort")).toHaveValue("high");
    // Shown as a value, yet submitted as null below: the user never chose it.
    expect(within(await card("tts-test")).getByLabelText("Model")).toHaveValue("tts-default");
    const price = within(group).getByLabelText("Price per 1k_tokens");
    await user.clear(price); await user.type(price, "0.016");
    await user.clear(within(group).getByLabelText("Daily cap (configured monetary unit)"));
    await user.click(screen.getByRole("button", { name: "Save provider settings" }));
    await waitFor(() => expect(lastPut(api, "/settings/providers")).toBeDefined());
    expect(lastPut(api, "/settings/providers")).toEqual({ providers: [
      { provider_id: "llm-test", role: "translation", adapter: "fake_llm", model: "m1", options: { effort: "high" }, unit_price: 0.016, daily_cap: null },
      { provider_id: "tts-test", role: "tts", adapter: "fake_tts", model: null, options: {}, unit_price: 0.01, daily_cap: 5 },
    ] } satisfies ProviderSettingsPut);
  });

  it("validates price and cap and blocks save", async () => {
    const { user } = renderApp({ route: ROUTE, api: settingsApi() });
    const group = await card("llm-test");
    const price = within(group).getByLabelText("Price per 1k_tokens");
    await user.clear(price); await user.type(price, "abc");
    expect(within(group).getByText("Enter a number")).toBeVisible();
    expect(price).toHaveAttribute("aria-invalid", "true");
    expect(price).toHaveAccessibleDescription("Enter a number");
    const cap = within(group).getByLabelText("Daily cap (configured monetary unit)");
    await user.clear(cap); await user.type(cap, "-1");
    expect(within(group).getByText("Must be 0 or more")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save provider settings" })).toBeDisabled();
  });

  it("warns when no daily cap is configured and shows spend in the configured monetary unit", async () => {
    const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ daily_cap: null, usage_today: 1.25 })] });
    renderApp({ route: ROUTE, api });
    const group = await card("llm-test");
    expect(within(group).getByText("No daily cap: requests to this provider are refused until you set one.")).toBeVisible();
    expect(within(group).getByText("Reserved/used today: 1.25 (configured monetary unit)")).toBeVisible();
    expect(group.textContent).not.toMatch(/USD|VND|\$/);
  });

  it("adds a provider row and maps server field errors onto it", async () => {
    const api = settingsApi()
      .on("GET", "/settings/providers", { providers: [fx.providerView()] })
      .fail("PUT", "/settings/providers", { status: 422, code: "VALIDATION_FAILED", message: "Check the provider settings", field_errors: { "providers.1.adapter": ["unknown adapter"] } });
    const { user } = renderApp({ route: ROUTE, api });
    await card("llm-test");
    await user.click(screen.getByRole("button", { name: "Add provider" }));
    const row = await screen.findByRole("group", { name: "New provider 2" });
    expect(within(row).queryByLabelText(/API key/)).toBeNull();
    await user.type(within(row).getByLabelText("Provider ID"), "my-llm");
    await user.selectOptions(within(row).getByLabelText("Role"), "translation");
    await user.type(within(row).getByLabelText("Adapter"), "nope");
    await user.type(within(row).getByLabelText("Daily cap (configured monetary unit)"), "3");
    await user.click(screen.getByRole("button", { name: "Save provider settings" }));
    expect(await within(row).findByText("unknown adapter")).toBeVisible();
    expect(lastPut(api, "/settings/providers")).toEqual({ providers: [
      { provider_id: "llm-test", role: "translation", adapter: "fake_llm", model: "m1", options: {}, unit_price: 0.01, daily_cap: 5 },
      { provider_id: "my-llm", role: "translation", adapter: "nope", model: null, options: {}, unit_price: null, daily_cap: 3 },
    ] });
  });

  it("confirms removing a saved provider and leaves it out of the next save", async () => {
    const api = settingsApi().on("PUT", "/settings/providers", { providers: [fx.providerView()] });
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("tts-test");
    await user.click(within(group).getByRole("button", { name: "Remove provider" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Remove tts-test? Its stored key is deleted too.");
    await user.click(within(dialog).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("group", { name: "Provider tts-test" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Save provider settings" }));
    await waitFor(() => expect(lastPut(api, "/settings/providers")).toEqual({ providers: [expect.objectContaining({ provider_id: "llm-test" })] }));
  });

  it("shows required adapter options for a new Azure TTS provider", async () => {
    const api = settingsApi().on("GET", "/settings/providers", {
      providers: [], adapters: { azure_tts: { ...fx.providers().providers[1].capabilities, option_keys: ["region"] } },
    }).on("PUT", "/settings/providers", { providers: [] });
    const { user } = renderApp({ route: ROUTE, api });
    await user.click(await screen.findByRole("button", { name: "Add provider" }));
    const row = screen.getByRole("group", { name: "New provider 1" });
    await user.type(within(row).getByLabelText("Provider ID"), "azure-voice");
    await user.selectOptions(within(row).getByLabelText("Role"), "tts");
    await user.type(within(row).getByLabelText("Adapter"), "azure_tts");
    expect(within(row).getByLabelText("Region")).toBeVisible();
    await user.type(within(row).getByLabelText("Region"), "southeastasia");
    await user.click(screen.getByRole("button", { name: "Save provider settings" }));
    expect(lastPut(api, "/settings/providers")).toEqual({ providers: [expect.objectContaining({ options: { region: "southeastasia" } })] });
  });

  it("blocks provider edits while a save is pending", async () => {
    const api = settingsApi();
    const pending = api.defer("PUT", "/settings/providers");
    const { user } = renderApp({ route: ROUTE, api });
    const group = await card("llm-test");
    const model = within(group).getByLabelText("Model");
    await user.clear(model);
    await user.type(model, "draft-model");
    await user.click(screen.getByRole("button", { name: "Save provider settings" }));
    expect(model).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add provider" })).toBeDisabled();
    expect(within(group).getByRole("button", { name: "Remove provider" })).toBeDisabled();
    expect(within(group).getByLabelText("API key for llm-test")).toBeDisabled();
    expect(within(group).getByRole("button", { name: "Delete key" })).toBeDisabled();
    await user.type(model, "-lost-edit");
    expect(model).toHaveValue("draft-model");
    pending.resolve(fx.providers({ providers: [fx.providerView({ model: "draft-model" }), fx.providers().providers[1]] }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Save provider settings" })).toBeEnabled());
    expect(within(await card("llm-test")).getByLabelText("Model")).toHaveValue("draft-model");
  });
});

describe("provider-form", () => {
  it("round-trips views to exact items and validates ids", () => {
    const rows = rowsFromResponse(fx.providers());
    expect(rows[0]).toMatchObject({ provider_id: "llm-test", unit_price: "0.01", daily_cap: "5", model: "m1" });
    expect(rows[1].model).toBe("");
    expect(Object.keys(toProviderSettingsPut(rows).providers[0]).sort()).toEqual(["adapter", "daily_cap", "model", "options", "provider_id", "role", "unit_price"]);
    const bad = [{ ...rows[0], provider_id: "Bad ID" }, { ...rows[1], provider_id: "llm-test", adapter: " " }, { ...rows[1], provider_id: "llm-test" }];
    const errors = validateProviderRows(bad);
    expect(errors["providers.0.provider_id"]).toBeTruthy();
    expect(errors["providers.2.provider_id"]).toBe("Provider ID must be unique");
    expect(errors["providers.1.adapter"]).toBe("Enter an adapter");
    expect(validateProviderRows([{ ...rows[0], unit_price: "1e400" }])["providers.0.unit_price"]).toBe("Enter a number");
  });
});

it("shows local readiness without billing or key controls", async () => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "ollama", adapter: "ollama_local", daily_cap: null, capabilities: { local: true, requires_key: false }, availability: { available: false, reason: "LOCAL_PROVIDER_UNAVAILABLE", detail: "Start Ollama" } })] });
  renderApp({ route: ROUTE, api });
  const group = await card("ollama");
  expect(within(group).queryByText("No key")).toBeNull();
  expect(within(group).queryByLabelText(/API key/)).toBeNull();
  expect(within(group).queryByLabelText(/Price per/)).toBeNull();
  expect(within(group).queryByLabelText(/Daily cap/)).toBeNull();
  expect(group).not.toHaveTextContent("Reserved/used today");
  expect(group).not.toHaveTextContent("No daily cap");
  expect(within(group).getByText("Start Ollama")).toBeVisible();
  expect(within(group).getByText("Local · no billing")).toBeVisible();
  expect(within(group).getByText("Not ready")).toHaveAttribute("data-variant", "warn");
});

it("shows an unknown provider role as received instead of crashing", async () => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "future", role: "image_gen" as never })] });
  renderApp({ route: ROUTE, api });
  const group = await card("future");
  expect(within(group).getByText("image_gen")).toBeVisible();
});

it.each([
  ["vizip_local", "Install the ViZipVoice model in Models"],
  ["vieneu_local", "Install the VieNeu-TTS model in Models"],
  ["f5_local", "Install the F5 voice model in Models"],
])("links %s to Models when its model is not installed", async (adapter, linkText) => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "voice", role: "tts", adapter, daily_cap: null, capabilities: { role: "tts", local: true, requires_key: false }, availability: { available: false, reason: "LOCAL_PROVIDER_UNAVAILABLE", detail: "Chưa cài" } })] });
  renderApp({ route: ROUTE, api });
  const group = await card("voice");
  expect(within(group).getByRole("link", { name: linkText })).toHaveAttribute("href", "/settings?section=models");
});

it("shows the Vietnamese voice pace help for the ViZipVoice speed option", async () => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "voice", role: "tts", adapter: "vizip_local", daily_cap: null, capabilities: { role: "tts", local: true, requires_key: false, option_keys: ["speed"] }, availability: { available: true } })] });
  renderApp({ route: ROUTE, api });
  const group = await card("voice");
  expect(within(group).getByText(/Vietnamese voice pace/)).toBeVisible();
});

it("keeps the provider draft when the language changes", async () => {
  const { user } = renderWithApi(<><LanguageSwitch /><SettingsPage /></>, settingsApi());
  const model = within(await card("llm-test")).getByLabelText("Model");
  expect(model).toHaveValue("m1");
  await user.clear(model); await user.type(model, "gpt-x");
  await user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  expect(await screen.findByRole("heading", { name: translateIn("vi", "settings.providers.title") })).toBeVisible();
  // The same input element survives the switch, now labelled in Vietnamese (getAll: other provider cards may have a Model field too).
  expect(screen.getAllByLabelText(translateIn("vi", "settings.providers.fields.model"))).toContain(model);
  expect(model).toHaveValue("gpt-x");
  expect(screen.getByText(translateIn("vi", "common.screens.unsavedChanges"))).toBeVisible(); // `dirty`, ProvidersSection.tsx:108,154
});

it("formats provider amounts in the active locale", async () => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ usage_today: 1.5 })] });
  renderWithApi(<SettingsPage />, api, undefined, { locale: "vi" });
  const unit = translateIn("vi", "settings.providers.money");
  expect(await screen.findByText(translateIn("vi", "settings.providers.usageToday", { amount: "1,5", unit }))).toBeVisible();
  expect(screen.queryByText(/1\.5/)).toBeNull();
});

it("shows provider validation messages in the active language", async () => {
  const { user } = renderWithApi(<SettingsPage />, settingsApi(), undefined, { locale: "vi" });
  const group = await screen.findByRole("group", { name: translateIn("vi", "settings.providers.group", { id: "llm-test" }) });
  const price = within(group).getByLabelText(translateIn("vi", "settings.providers.fields.price", { unit: "1k_tokens" }));
  await user.clear(price); await user.type(price, "abc");
  expect(within(group).getByText(translateIn("vi", "settings.providers.validation.number"))).toBeVisible();
  expect(price).toHaveAccessibleDescription(translateIn("vi", "settings.providers.validation.number"));
  expect(within(group).queryByText("Enter a number")).toBeNull();
});

it("reads the workflow mode copy in the active language", () => {
  setActiveLocale("en");
  try {
    expect(WORKFLOW_MODES[0].help).toBe("Code runs OCR → translation → voice. You review it yourself.");
    setActiveLocale("vi");
    expect(WORKFLOW_MODES[0].help).toBe("Code chạy OCR → dịch → voice. Bạn tự duyệt.");
  } finally {
    setActiveLocale("en");
  }
});

it("keeps the remove-provider copy while the confirmation closes", async () => {
  holdClosingAlertDialogs();
  const { user } = renderApp({ route: ROUTE, api: settingsApi() });
  const group = await card("tts-test");
  await user.click(within(group).getByRole("button", { name: "Remove provider" }));
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(screen.queryByRole("group", { name: "Provider tts-test" })).toBeNull());
  const closing = alertDialogNode();
  expect(closing).toHaveAttribute("data-state", "closed");
  expect(closing).toHaveTextContent("Remove provider");
  expect(closing).toHaveTextContent("Remove tts-test? Its stored key is deleted too.");
});

const localVoice = (over: Parameters<typeof fx.providerView>[0] = {}, defaults: Record<string, string> = { speed: "0.65" }) => {
  const view = fx.providerView({ provider_id: "voice", role: "tts", adapter: "vizip_local", model: null, unit_price: null, daily_cap: null,
    capabilities: { role: "tts", local: true, requires_key: false, option_keys: ["speed"], default_model: "vizip-default" }, availability: { available: true }, ...over });
  return { ...view, capabilities: { ...view.capabilities, option_defaults: defaults } } as typeof view;
};

it("shows a ready local provider as a green pill beside the local one", async () => {
  renderApp({ route: ROUTE, api: settingsApi().on("GET", "/settings/providers", { providers: [localVoice()] }) });
  const group = await card("voice");
  expect(within(group).getByText("Ready")).toHaveAttribute("data-variant", "ok");
  expect(within(group).getByText("Local · no billing")).toBeVisible();
  expect(within(group).getByRole("button", { name: "Remove provider" })).toHaveAttribute("data-variant", "destructive");
});

it("groups voice providers before translation and gives the two roles different colours", async () => {
  const { user } = renderApp({ route: ROUTE, api: settingsApi() });
  await card("llm-test");
  const order = () => screen.getAllByRole("group", { name: /provider/i }).map((g) => g.getAttribute("aria-label"));
  expect(order()).toEqual(["Provider tts-test", "Provider llm-test"]); // the server sent translation first
  const tone = async (id: string, role: string) => within(await card(id)).getByText(role).getAttribute("data-variant");
  expect(await tone("tts-test", "Voice (TTS)")).not.toBe(await tone("llm-test", "Translation"));
  // A new row joins the group of its role.
  await user.click(screen.getByRole("button", { name: "Add provider" }));
  expect(order()).toEqual(["Provider tts-test", "Provider llm-test", "New provider 3"]);
  await user.selectOptions(within(screen.getByRole("group", { name: "New provider 3" })).getByLabelText("Role"), "tts");
  expect(order()).toEqual(["Provider tts-test", "New provider 3", "Provider llm-test"]);
});

it("puts a server error on the submitted row although the cards are shown in another order", async () => {
  const api = settingsApi().fail("PUT", "/settings/providers", { status: 422, code: "VALIDATION_FAILED", message: "Check", field_errors: { "providers.0.model": ["unknown model"] } });
  const { user } = renderApp({ route: ROUTE, api });
  await card("llm-test");
  await user.click(screen.getByRole("button", { name: "Save provider settings" }));
  expect(await within(await card("llm-test")).findByText("unknown model")).toBeVisible();
  expect(within(await card("tts-test")).queryByText("unknown model")).toBeNull();
});

it("fills empty fields with the real defaults without making them a choice", async () => {
  const response = { providers: [localVoice()] };
  const api = settingsApi().on("GET", "/settings/providers", response).on("PUT", "/settings/providers", response);
  const { user } = renderApp({ route: ROUTE, api });
  const group = await card("voice");
  const speed = within(group).getByLabelText("Speed");
  expect(within(group).getByLabelText("Model")).toHaveValue("vizip-default");
  expect(speed).toHaveValue("0.65");
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  // Clearing stays empty while typing, and the default comes back once the user leaves the field.
  await user.clear(speed);
  expect(speed).toHaveValue("");
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  await user.type(speed, "0.65");
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  await user.type(speed, "5");
  expect(speed).toHaveValue("0.655");
  expect(screen.getByText("Unsaved changes")).toBeVisible();
  await user.clear(speed);
  await user.tab();
  expect(speed).toHaveValue("0.65");
  await user.click(screen.getByRole("button", { name: "Save provider settings" }));
  await waitFor(() => expect(lastPut(api, "/settings/providers")).toEqual({ providers: [expect.objectContaining({ model: null, options: {} })] }));
});

it("keeps a stored value that happens to equal the default", async () => {
  const response = { providers: [localVoice({ model: "vizip-default", options: { speed: "0.65" } })] };
  const api = settingsApi().on("GET", "/settings/providers", response).on("PUT", "/settings/providers", response);
  const { user } = renderApp({ route: ROUTE, api });
  await card("voice");
  await user.click(screen.getByRole("button", { name: "Save provider settings" }));
  await waitFor(() => expect(lastPut(api, "/settings/providers")).toEqual({ providers: [expect.objectContaining({ model: "vizip-default", options: { speed: "0.65" } })] }));
});
