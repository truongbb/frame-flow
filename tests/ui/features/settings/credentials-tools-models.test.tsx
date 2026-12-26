import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createFakeEvents } from "../../support/fake-events";
import { fx } from "../../support/fixtures";
import { resetStores, settingsApi } from "./settings-support";
import { translateIn } from "@/i18n";
import { formatBytes, formatUtc } from "@/i18n/format";

beforeEach(resetStores);
const ROUTE = "/settings?section=models";
const T1 = "2026-12-12T09:30:00.000Z";
const group = (name: string) => screen.findByRole("group", { name });
const socket = async (events: ReturnType<typeof renderApp>["events"]) => { await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0)); return events.sockets[0]; };
const global = { project_id: null, source_video_id: null, batch_id: null };

describe("source cookies", () => {
  it("imports cookies.txt with a multipart PUT and shows status without contents", async () => {
    const api = settingsApi().on("PUT", "/settings/source-credentials/douyin", fx.credential({ platform: "douyin", present: true, kind: "cookies_txt", status: "unverified", imported_at: T1 }));
    const { user } = renderApp({ route: "/settings?section=cookies", api });
    const block = await group("Cookies Douyin");
    expect(within(block).getByText("No cookies imported")).toBeVisible();
    const file = new File(["# Netscape HTTP Cookie File\n.douyin.com\tTRUE\t/\tTRUE\t0\tsessionid\tCOOKIE-SECRET-VALUE\n"], "cookies.txt", { type: "text/plain" });
    const input = within(block).getByLabelText("Import cookies.txt for Douyin");
    expect(input).toHaveAttribute("accept", ".txt,text/plain");
    await user.upload(input, file);
    await waitFor(() => expect(within(block).getByText("Not yet used")).toBeVisible());
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/settings/source-credentials/douyin");
    expect(put?.projectId).toBeUndefined();
    expect((put?.body as FormData).get("file")).toBe(file);
    expect(document.body.innerHTML).not.toContain("COOKIE-SECRET-VALUE");
  });

  it("shows the field error of an invalid cookie file", async () => {
    const api = settingsApi().fail("PUT", "/settings/source-credentials/bilibili", { status: 422, code: "CREDENTIAL_INVALID", message: "Not a cookies.txt file", field_errors: { file: ["Not a Netscape cookies.txt file"] } });
    const { user } = renderApp({ route: "/settings?section=cookies", api });
    const block = await group("Cookies Bilibili");
    await user.upload(within(block).getByLabelText("Import cookies.txt for Bilibili"), new File(["x"], "c.txt", { type: "text/plain" }));
    expect(await within(block).findByText("Not a Netscape cookies.txt file")).toBeVisible();
  });

  it("shows the re-import hint for SOURCE_AUTH_REQUIRED and confirms removal", async () => {
    const api = settingsApi()
      .on("GET", "/settings/source-credentials", [fx.credential({ present: true, kind: "cookies_txt", status: "failing", imported_at: T1, last_failure_at: T1, last_failure_code: "SOURCE_AUTH_REQUIRED" }), fx.credential({ platform: "douyin" })])
      .on("DELETE", "/settings/source-credentials/bilibili", undefined);
    const { user } = renderApp({ route: "/settings?section=cookies", api });
    const block = await group("Cookies Bilibili");
    expect(within(block).getByText("Failing")).toBeVisible();
    expect(within(block).getByText("SOURCE_AUTH_REQUIRED")).toBeVisible();
    expect(within(block).getByText("Fresh cookies needed — re-import cookies or update yt-dlp")).toBeVisible();
    await user.click(within(block).getByRole("button", { name: "Remove cookies" }));
    const dialog = screen.getByRole("alertdialog");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Remove cookies" }));
    await waitFor(() => expect(within(block).getByText("No cookies imported")).toBeVisible());
    expect(api.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual(["/settings/source-credentials/bilibili"]);
  });

  it("keeps concurrent cookie imports from overwriting each other", async () => {
    const api = settingsApi();
    const first = api.defer("PUT", "/settings/source-credentials/bilibili");
    const second = api.defer("PUT", "/settings/source-credentials/douyin");
    const { user } = renderApp({ route: "/settings?section=cookies", api });
    const bilibili = await group("Cookies Bilibili");
    const douyin = await group("Cookies Douyin");
    await user.upload(within(bilibili).getByLabelText("Import cookies.txt for Bilibili"), new File(["b"], "b.txt"));
    await user.upload(within(douyin).getByLabelText("Import cookies.txt for Douyin"), new File(["d"], "d.txt"));
    first.resolve(fx.credential({ platform: "bilibili", present: true, status: "working" }));
    second.resolve(fx.credential({ platform: "douyin", present: true, status: "working" }));
    await waitFor(() => expect(within(bilibili).getByText("Working")).toBeVisible());
    expect(within(douyin).getByText("Working")).toBeVisible();
  });
});

describe("yt-dlp", () => {
  it("reconciles completion between the initial GET and WebSocket authentication", async () => {
    const running = fx.job({ id: "initial-gap", kind: "tool_update", state: "running", project_id: null, source_video_id: null });
    const api = settingsApi().on("GET", "/tools", fx.tools({ ytdlp: { update_job: running } }));
    const events = createFakeEvents({ autoAuthenticate: false });
    renderApp({ route: "/settings?section=tools", api, events });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    await waitFor(() => expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeDisabled());
    api.on("GET", "/tools", fx.tools({ ytdlp: { active: { version: "2026.12.11" }, update_job: null } }));
    const s = await socket(events);
    act(() => s.authenticate());
    await waitFor(() => expect(within(section).getByText("2026.12.11")).toBeVisible());
    expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeEnabled();
  });

  it("reconciles a missed terminal event after reconnect without remaining stuck", async () => {
    const api = settingsApi().on("POST", "/tools/yt-dlp/update", { job_id: "missed-tool" });
    const { user, events } = renderApp({ route: "/settings?section=tools", api });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    await user.click(await within(section).findByRole("button", { name: "Update yt-dlp" }));
    const s = await socket(events);
    expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeDisabled();
    api.on("GET", "/tools", fx.tools({ ytdlp: { active: { version: "2026.12.09" }, update_job: null } }));
    act(() => s.drop(1006));
    await waitFor(() => expect(events.sockets.length).toBe(2));
    await waitFor(() => expect(within(section).getByText("2026.12.09")).toBeVisible());
    expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeEnabled();
    expect(within(section).queryByRole("group", { name: "yt-dlp update" })).toBeNull();
  });

  it("tracks a yt-dlp update job by events and refetches tools on completion", async () => {
    const api = settingsApi().on("POST", "/tools/yt-dlp/update", { job_id: "t1" });
    const { user, events } = renderApp({ route: "/settings?section=tools", api });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    await waitFor(() => expect(within(section).getByText("2026.10.01")).toBeVisible());
    await user.click(within(section).getByRole("button", { name: "Update yt-dlp" }));
    const s = await socket(events);
    s.emit({ ...global, job_id: "t1", job_revision: 2, state: "running", step: "downloading", progress: 0.5 });
    // JobProgress shows an indeterminate bar until the first progress event arrives.
    await waitFor(() => expect(within(section).getByRole("progressbar", { name: "yt-dlp update progress" })).toHaveAttribute("value", "0.5"));
    expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeDisabled();
    api.on("GET", "/tools", fx.tools({ ytdlp: { active: { version: "2026.12.01" }, previous: { id: "t-p", version: "2026.10.01", sha256: "y", installed_at: T1, is_active: false }, update_job: null } }));
    s.emit({ ...global, job_id: "t1", job_revision: 3, state: "completed", step: "done", progress: 1 });
    await waitFor(() => expect(within(section).getByText("2026.12.01")).toBeVisible());
    expect(within(section).queryByRole("progressbar")).toBeNull();
    expect(within(section).getByRole("button", { name: "Roll back to 2026.10.01" })).toBeEnabled();
    expect(api.calls.some((c) => c.path.startsWith("/jobs"))).toBe(false);
  });

  it("reports a failed update and keeps showing the old active version", async () => {
    const running = fx.job({ id: "t2", kind: "tool_update", state: "running", step: "downloading", revision: 2, project_id: null, source_video_id: null });
    const api = settingsApi().on("GET", "/tools", fx.tools({ ytdlp: { update_job: running } }));
    const { events } = renderApp({ route: "/settings?section=tools", api });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    await waitFor(() => expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeDisabled());
    api.on("GET", "/tools", fx.tools());
    (await socket(events)).emit({ ...global, job_id: "t2", job_revision: 4, state: "failed", step: "smoke_test" });
    expect(await within(section).findByText("Update failed — the previous version is still active")).toBeVisible();
    expect(within(section).getByText("2026.10.01")).toBeVisible();
    expect(within(section).getByRole("button", { name: "Update yt-dlp" })).toBeEnabled();
    expect(api.calls.some((c) => c.path.startsWith("/jobs"))).toBe(false);
  });

  it("rolls back to the previous version and shows smoke-test failure", async () => {
    const previous = { id: "t-p", version: "2026.09.01", sha256: "y", installed_at: T1, is_active: false };
    const api = settingsApi()
      .on("GET", "/tools", fx.tools({ ytdlp: { previous } }))
      .fail("POST", "/tools/yt-dlp/rollback", { status: 502, code: "TOOL_SMOKE_TEST_FAILED", message: "smoke failed" });
    const { user } = renderApp({ route: "/settings?section=tools", api });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    await user.click(await within(section).findByRole("button", { name: "Roll back to 2026.09.01" }));
    expect(await within(section).findByText("Previous version failed its check; current version kept")).toBeVisible();
    api.on("POST", "/tools/yt-dlp/rollback", fx.tools({ ytdlp: { active: { ...previous, is_active: true }, previous: null } }));
    await user.click(within(section).getByRole("button", { name: "Roll back to 2026.09.01" }));
    await waitFor(() => expect(within(section).queryByRole("button", { name: /Roll back/ })).toBeNull());
    expect(within(section).getByText("2026.09.01")).toBeVisible();
  });
});

describe("yt-dlp versions", () => {
  const versions = [
    { version: "2026.12.12", published_at: T1, installed: false, is_active: false },
    { version: "2026.12.01", published_at: T1, installed: true, is_active: true },
    { version: "2026.09.01", published_at: T1, installed: true, is_active: false },
  ];
  it("switches to any listed version", async () => {
    const api = settingsApi().on("GET", "/tools/yt-dlp/versions", { versions, online: true }).on("POST", "/tools/yt-dlp/update", { job_id: "t9" });
    const { user } = renderApp({ route: "/settings?section=tools", api });
    const section = await screen.findByRole("region", { name: "Download tool (yt-dlp)" });
    const use = await within(section).findByRole("button", { name: "Use this version" });
    expect(use).toBeDisabled();
    expect(await within(section).findByRole("option", { name: "2026.12.01 · in use" })).toBeDisabled();
    await user.selectOptions(within(section).getByLabelText("Other version"), "2026.09.01");
    await user.click(use);
    await waitFor(() => expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({ version: "2026.09.01" }));
  });
  it("says when only the copies on this computer are listed", async () => {
    const api = settingsApi().on("GET", "/tools/yt-dlp/versions", { versions: versions.slice(1), online: false });
    renderApp({ route: "/settings?section=tools", api });
    expect(await screen.findByText(/Could not reach GitHub/)).toBeVisible();
  });
});

describe("models", () => {
  it("explains in Vietnamese why VieNeu cannot be installed on this computer", async () => {
    const model = { ...fx.model({ model_id: "vieneu-tts-v3-turbo", area: "tts", status: "not_installed" }),
      installable: false, unavailable_reason: "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows" };
    const api = settingsApi().on("GET", "/models", { models: [model] });
    renderApp({ route: ROUTE, api, locale: "vi" });
    const row = await group("Mô hình vieneu-tts-v3-turbo");
    expect(within(row).getByText(/chip Apple Silicon và Windows 64-bit/)).toBeVisible();
    expect(within(row).queryByRole("button", { name: "Cài đặt" })).toBeNull();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("translates a failed VieNeu library install and keeps pip's reason", async () => {
    const model = { ...fx.model({ model_id: "vieneu-tts-v3-turbo", area: "tts", status: "not_installed" }),
      install_error_code: "MODEL_DOWNLOAD_FAILED",
      install_error_detail: "VieNeu-TTS libraries could not be installed. Retry from Models. ERROR: No space left on device" };
    const api = settingsApi().on("GET", "/models", { models: [model] });
    renderApp({ route: ROUTE, api, locale: "vi" });
    const row = await group("Mô hình vieneu-tts-v3-turbo");
    expect(within(row).getByText("Không cài được thư viện VieNeu-TTS. Hãy thử lại trong mục Mô hình. ERROR: No space left on device")).toBeVisible();
  });

  it("keeps the failed install's code and detail visible after reopening Settings", async () => {
    const model = { ...fx.model({ model_id: "broken", status: "not_installed" }),
      install_error_code: "MODEL_DOWNLOAD_FAILED", install_error_detail: "The model server returned HTTP 403" };
    const api = settingsApi().on("GET", "/models", { models: [model] });
    renderApp({ route: ROUTE, api });
    const row = await group("Model broken");
    expect(within(row).getByText(/The model server returned HTTP 403/)).toBeVisible();
    expect(within(row).getByText(/MODEL_DOWNLOAD_FAILED/)).toBeVisible();
    expect(within(row).getByRole("button", { name: "Install" })).toBeEnabled();
  });

  it("reconciles a missed model completion on reconnect", async () => {
    const api = settingsApi()
      .on("GET", "/models", { models: [fx.model({ model_id: "missed", status: "not_installed", installed_at: null })] })
      .on("POST", "/models/missed/install", { model_id: "missed", status: "installing", job_id: "missed-model" });
    const { user, events } = renderApp({ route: ROUTE, api });
    const row = await group("Model missed");
    await user.click(within(row).getByRole("button", { name: "Install" }));
    const s = await socket(events);
    api.on("GET", "/models", { models: [fx.model({ model_id: "missed", status: "installed", install_job_id: null })] });
    act(() => s.drop(1006));
    await waitFor(() => expect(events.sockets.length).toBe(2));
    await waitFor(() => expect(within(row).getByText("Installed")).toBeVisible());
    expect(within(row).queryByText(/Installing/)).toBeNull();
  });

  it("installs a model explicitly and refetches models when the job ends", async () => {
    const api = settingsApi()
      .on("GET", "/models", { models: [fx.model({ model_id: "m1", status: "not_installed", installed_at: null })] })
      .on("POST", "/models/m1/install", { model_id: "m1", status: "installing", job_id: "mi1" });
    const { user, events } = renderApp({ route: ROUTE, api });
    const row = await group("Model m1");
    expect(within(row).getByText("1.5 MB")).toBeVisible();
    expect(within(row).getByText("Default")).toBeVisible();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
    await user.click(within(row).getByRole("button", { name: "Install" }));
    const s = await socket(events);
    s.emit({ ...global, job_id: "mi1", job_revision: 2, state: "running", step: "downloading", progress: 0.3 });
    await waitFor(() => expect(within(row).getByRole("progressbar", { name: "m1 install progress" })).toHaveAttribute("value", "0.3"));
    api.on("GET", "/models", { models: [fx.model({ model_id: "m1", status: "installed" })] });
    s.emit({ ...global, job_id: "mi1", job_revision: 3, state: "completed", step: "done", progress: 1 });
    await waitFor(() => expect(within(row).getByText("Installed")).toBeVisible());
    expect(within(row).queryByRole("button", { name: "Install" })).toBeNull();
    expect(api.calls.some((c) => c.path.startsWith("/jobs"))).toBe(false);
  });

  it("resumes tracking an install already in progress on load and reports a failure", async () => {
    const api = settingsApi().on("GET", "/models", { models: [fx.model({ model_id: "w1", area: "asr", status: "not_installed", installed_at: null, install_job_id: "m9" })] });
    const { events } = renderApp({ route: ROUTE, api });
    const row = await group("Model w1");
    expect(within(screen.getByRole("group", { name: "ASR models" })).getByText("w1")).toBeVisible();
    const s = await socket(events);
    s.emit({ ...global, job_id: "m9", job_revision: 2, state: "running", progress: 0.6 });
    await waitFor(() => expect(within(row).getByRole("progressbar", { name: "w1 install progress" })).toHaveAttribute("value", "0.6"));
    api.on("GET", "/models", { models: [fx.model({ model_id: "w1", area: "asr", status: "not_installed", installed_at: null, install_job_id: null })] });
    s.emit({ ...global, job_id: "m9", job_revision: 3, state: "failed" });
    expect(await within(row).findByText("Install failed")).toBeVisible();
    expect(within(row).getByRole("button", { name: "Install" })).toBeEnabled();
  });

  it("shows model status, size and install date in Vietnamese", async () => {
    const model = fx.model({ model_id: "asr-large", area: "asr", status: "installed", installed_at: "2026-12-01T08:00:00Z", size_bytes: 1_610_612_736 });
    renderApp({ route: ROUTE, api: settingsApi().on("GET", "/models", { models: [model] }), locale: "vi" });
    expect(await screen.findByRole("heading", { name: translateIn("vi", "settings.models.title") })).toBeVisible();
    // Still fails after Step 3 adds the keys: the status chip is the English literal "Installed" until Step 4 (ModelsSection.tsx:39).
    expect(screen.getByText(translateIn("vi", "settings.models.status.installed"))).toBeVisible();
    expect(screen.queryByText("Installed")).toBeNull();
    // Sizes and dates already follow the active locale through P1's lib/format delegates; these lock that in.
    expect(screen.getByText(formatBytes(1_610_612_736, "vi"), { exact: false })).toBeVisible(); // "1,5 GB"
    expect(screen.getByText(formatUtc("2026-12-01T08:00:00Z", "vi"), { exact: false })).toBeVisible();
  });

  it("offers reinstall for a corrupt model", async () => {
    const api = settingsApi()
      .on("GET", "/models", { models: [fx.model({ model_id: "ocr-bad", status: "corrupt", installed_at: null })] })
      .on("POST", "/models/ocr-bad/install", { model_id: "ocr-bad", status: "installed", job_id: null });
    const { user } = renderApp({ route: ROUTE, api });
    const row = await group("Model ocr-bad");
    expect(within(row).getByText("Damaged")).toBeVisible();
    api.on("GET", "/models", { models: [fx.model({ model_id: "ocr-bad", status: "installed" })] });
    await user.click(within(row).getByRole("button", { name: "Reinstall" }));
    await waitFor(() => expect(within(row).getByText("Installed")).toBeVisible());
  });
});

it("requires non-commercial acknowledgement before installing F5 TTS", async () => {
  const api = settingsApi().on("GET", "/models", { models: [fx.model({ model_id: "f5-tts-vi-vivoice", area: "tts", license: "CC-BY-NC-4.0", status: "not_installed" })] }).on("POST", "/models/f5-tts-vi-vivoice/install", { status: "installed", job_id: null });
  const { user } = renderApp({ route: ROUTE, api });
  const block = await screen.findByRole("group", { name: "TTS models" });
  const install = within(block).getByRole("button", { name: "Install" });
  expect(install).toBeDisabled();
  await user.click(within(block).getByRole("checkbox", { name: /non-commercial/ }));
  expect(install).toBeEnabled();
});

it("keeps model license acknowledgement after leaving and reopening Settings", async () => {
  const api = settingsApi().on("GET", "/models", { models: [fx.model({ model_id: "f5-tts-vi-vivoice", area: "tts", license: "CC-BY-NC-4.0", status: "not_installed" })] });
  const first = renderApp({ route: ROUTE, api });
  const row = await group("Model f5-tts-vi-vivoice");
  await first.user.click(within(row).getByRole("checkbox", { name: /non-commercial/ }));
  first.unmount();
  renderApp({ route: ROUTE, api });
  const reopened = await group("Model f5-tts-vi-vivoice");
  expect(within(reopened).getByRole("checkbox", { name: /non-commercial/ })).toBeChecked();
  expect(within(reopened).getByRole("button", { name: "Install" })).toBeEnabled();
});

it("shows engine versions, backends and this computer in About", async () => {
  renderApp({ route: "/settings?section=about", api: settingsApi() });
  const section = await screen.findByRole("region", { name: "About" });
  const value = (term: string) => within(section).getByText(term).nextElementSibling;
  await waitFor(() => expect(value("FrameFlow")).toHaveTextContent("0.1.0"));
  expect(value("yt-dlp")).toHaveTextContent("Not available");
  expect(value("Text recognition (OCR)")).toHaveTextContent("Available · rapidocr");
  expect(value("Speech recognition (ASR)")).toHaveTextContent("Unavailable");
  await waitFor(() => expect(value("Computer")).toHaveTextContent("darwin · arm64 · 8 cores · 16.0 GB"));
});

it("shows a cookie status the UI does not know as received instead of failing to render", async () => {
  const cookie = { ...fx.credential({ present: true, kind: "cookies_txt", imported_at: T1 }), status: "expired" } as unknown as ReturnType<typeof fx.credential>;
  renderApp({ route: "/settings?section=cookies", api: settingsApi().on("GET", "/settings/source-credentials", [cookie]) });
  expect(within(await group("Cookies Bilibili")).getByText("expired")).toBeVisible();
});

it("shows a model status the UI does not know as received instead of failing to render", async () => {
  const model = { ...fx.model({ model_id: "odd", installed_at: null }), status: "downloading" } as unknown as ReturnType<typeof fx.model>;
  renderApp({ route: ROUTE, api: settingsApi().on("GET", "/models", { models: [model] }) });
  expect(within(await group("Model odd")).getByText("downloading")).toBeVisible();
});

describe("uninstalling a model", () => {
  const installed = () => fx.model({ model_id: "asr-large", area: "asr", status: "installed" });

  it("names the size and what stops working before it deletes anything", async () => {
    const api = settingsApi().on("GET", "/models", { models: [installed()] })
      .on("DELETE", "/models/asr-large", { ...installed(), status: "not_installed", installed_at: null });
    const { user } = renderApp({ route: ROUTE, api });
    const row = await group("Model asr-large");
    await user.click(within(row).getByRole("button", { name: "Uninstall" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Uninstall asr-large and free 1.5 MB? Extracting subtitles from speech with this model stops working until you install it again.");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Uninstall" }));
    expect(await within(row).findByText("Not installed")).toBeVisible();
    expect(within(row).getByRole("button", { name: "Install" })).toBeEnabled();
  });

  it("updates the voice's readiness in the providers tab and keeps what was typed there", async () => {
    const model = fx.model({ model_id: "vizip-default", area: "tts", status: "installed" });
    const voice = (available: boolean) => ({ providers: [fx.providerView({
      provider_id: "voice", role: "tts", adapter: "vizip_local", daily_cap: null, availability: { available },
      capabilities: { role: "tts", local: true, requires_key: false, option_keys: ["speed"], default_model: "vizip-default" },
    } as never)] });
    const api = settingsApi().on("GET", "/settings/providers", voice(true)).on("GET", "/models", { models: [model] })
      .on("DELETE", "/models/vizip-default", { ...model, status: "not_installed", installed_at: null });
    const { user } = renderApp({ route: "/settings?section=providers", api });
    const card = await group("Provider voice");
    expect(within(card).getByText("Ready")).toBeVisible();
    const field = within(card).getByRole("textbox", { name: /Model/ });
    await user.clear(field);
    await user.type(field, "draft-model");
    await user.click(screen.getByRole("tab", { name: "Models" }));
    const row = await group("Model vizip-default");
    api.on("GET", "/settings/providers", voice(false));
    await user.click(within(row).getByRole("button", { name: "Uninstall" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Uninstall" }));
    expect(await within(row).findByText("Not installed")).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "Providers" }));
    const after = await group("Provider voice");
    await waitFor(() => expect(within(after).queryByText("Ready")).toBeNull());
    expect(within(after).getByText("Not ready")).toBeVisible();
    expect(within(after).getByRole("textbox", { name: /Model/ })).toHaveValue("draft-model");
  });

  it("says plainly that a model in use was not uninstalled", async () => {
    const api = settingsApi().on("GET", "/models", { models: [installed()] })
      .fail("DELETE", "/models/asr-large", { status: 409, code: "MODEL_IN_USE" as never, message: "The model is in use" });
    const { user } = renderApp({ route: ROUTE, api });
    const row = await group("Model asr-large");
    await user.click(within(row).getByRole("button", { name: "Uninstall" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Uninstall" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/asr-large was not uninstalled because it is being installed, or a job or AI run still needs it/);
    expect(within(row).getByText("Installed")).toBeVisible();
  });
});

it("opens the models tab for ?section=models and the providers tab for the retired ?section=pending", async () => {
  const first = renderApp({ route: ROUTE, api: settingsApi() });
  expect(await screen.findByRole("tab", { name: "Models" })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("button", { name: "Providers & models" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("button", { name: /Unknown outcomes/ })).toBeNull();
  first.unmount();
  renderApp({ route: "/settings?section=pending", api: settingsApi() });
  expect(await screen.findByRole("tab", { name: "Providers" })).toHaveAttribute("aria-selected", "true");
});
