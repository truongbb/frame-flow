import { beforeEach, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { translateIn } from "@/i18n";
import { useConnectionStore } from "@/lib/connection-store";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { capabilities, health } from "./fixtures";

// Tauri commands and the native folder picker are mocked; `vi.hoisted` lets the factories and the tests share the spies.
const desktop = vi.hoisted(() => ({
  getModelsDir: vi.fn(async () => ({ path: "/models", is_default: true })),
  setModelsDir: vi.fn(async () => ({ state: "ready" as const, port: 5000 })),
}));
vi.mock("@/lib/desktop", () => desktop);
const dialog = vi.hoisted(() => ({ open: vi.fn(async () => "/Volumes/Big/models") }));
vi.mock("@tauri-apps/plugin-dialog", async (importOriginal) => ({ ...(await importOriginal<object>()), open: dialog.open }));

beforeEach(() => {
  vi.clearAllMocks(); // clears calls, keeps the implementations above
  // refreshSidecarConnection reuses the stored API for the same URL/token (app/SidecarGate.tsx:16), so without this
  // a later test would keep the first test's mock API and its issues.
  useConnectionStore.getState().reset();
});
const diagnosticsApi = () => createMockApi().on("GET", "/health", health).on("GET", "/capabilities", capabilities);

it("shows engine state, sorted translated issues and the models folder", async () => {
  renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  expect(await screen.findByRole("heading", { level: 1, name: "Diagnostics" })).toBeVisible();
  const issues = await screen.findByRole("list", { name: "Issues" });
  expect(within(issues).getAllByRole("listitem").map((li) => li.dataset.code)).toEqual(["FFMPEG_MISSING", "DISK_SPACE_LOW", "CPU_ENCODER_FALLBACK"]);
  expect(within(issues).getByText(translateIn("en", "diagnostics.codes.FFMPEG_MISSING"))).toBeVisible();
  expect(within(issues).getByText(translateIn("en", "diagnostics.issueAction.FFMPEG_MISSING"))).toBeVisible();
  expect(await screen.findByText("/models (default)")).toBeVisible(); // exact: capabilities.models_dir "/tmp/models" may also show
  // The free space behind DISK_SPACE_LOW stays visible, since the translated summary drops the engine's number.
  const hardware = screen.getByRole("region", { name: "Hardware" });
  expect(within(hardware).getByText("Free disk space").nextElementSibling).toHaveTextContent("10 B");
});
it("shows why the engine is unavailable, with its error output reachable by keyboard", async () => {
  const sidecar = createFakeSidecar({ state: "unavailable", reason: "Port 5000 is in use", exit_code: 3, stderr_tail: ["bind failed"] });
  renderApp({ route: "/diagnostics", sidecar });
  const engine = await screen.findByRole("region", { name: "Local engine" });
  expect(await within(engine).findByText("Port 5000 is in use")).toBeVisible();
  expect(within(engine).getByText("Unavailable")).toBeVisible();
  expect(within(engine).getByText("Exit code 3")).toBeVisible();
  const output = within(engine).getByRole("region", { name: "Engine error output" });
  expect(output).toHaveTextContent("bind failed");
  expect(output).toHaveAttribute("tabindex", "0");
  expect(within(engine).getByRole("button", { name: "Restart engine" })).toBeVisible();
});
it("shows a local provider's model problem as provider detail", async () => {
  const issue = { code: "LOCAL_PROVIDER_UNAVAILABLE", severity: "warning", area: "tts", summary: "Local voice (F5-TTS) for provider f5: its model is missing.", action: "Download the F5-TTS model, then restart the engine." };
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, issues: [issue] }) });
  const row = within(await screen.findByRole("list", { name: "Issues" })).getByRole("listitem");
  expect(within(row).getByText(translateIn("en", "diagnostics.codes.LOCAL_PROVIDER_UNAVAILABLE"))).toBeVisible();
  expect(within(row).getByText(translateIn("en", "diagnostics.issueAction.LOCAL_PROVIDER_UNAVAILABLE"))).toBeVisible();
  expect(row.querySelector('[data-slot="issue-detail"]')).toHaveTextContent(`${issue.summary} ${issue.action}`);
});
it("lists one row per local provider issue, without React key warnings", async () => {
  // The engine sends one LOCAL_PROVIDER_UNAVAILABLE issue per local provider, so a code can repeat.
  const errors = vi.spyOn(console, "error");
  const provider = (id: string) => ({ code: "LOCAL_PROVIDER_UNAVAILABLE", severity: "warning", area: "tts", summary: `Local voice (F5-TTS) for provider ${id}: its model is missing.`, action: "Download the F5-TTS model, then restart the engine." });
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, issues: [provider("f5"), provider("f5b")] }) });
  const issues = await screen.findByRole("list", { name: "Issues" });
  expect(within(issues).getAllByRole("listitem")).toHaveLength(2);
  expect([...issues.querySelectorAll('[data-slot="issue-detail"]')].map((el) => el.textContent)).toEqual([
    expect.stringContaining("provider f5:"),
    expect.stringContaining("provider f5b:"),
  ]);
  expect(errors.mock.calls.filter((args) => args.some((a) => String(a).includes("same key")))).toEqual([]);
});
it("shows an issue with an unknown severity as received", async () => {
  const issue = { code: "DISK_SPACE_LOW", severity: "critical", area: "storage", summary: "Less than 20 GiB free (3.0 GiB).", action: "Free disk space." };
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, issues: [issue] }) });
  const row = within(await screen.findByRole("list", { name: "Issues" })).getByRole("listitem");
  expect(within(row).getByText("critical")).toBeVisible();
  expect(within(row).getByText(translateIn("en", "diagnostics.codes.DISK_SPACE_LOW"))).toBeVisible();
});
it("closes the confirmation and shows the error when changing the models folder fails", async () => {
  desktop.setModelsDir.mockRejectedValueOnce(new Error("The folder is read-only"));
  const { user } = renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  expect(await screen.findByText("/models (default)")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Use default" }));
  await user.click(within(await screen.findByRole("alertdialog", { name: "Change models folder" })).getByRole("button", { name: "Change folder" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(await screen.findByRole("alert")).toHaveTextContent("Error: The folder is read-only");
  expect(screen.getByText("/models (default)")).toBeVisible(); // the current folder is unchanged
});
it("asks before changing the models folder because the engine restarts", async () => {
  const { user } = renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  expect(await screen.findByText("/models (default)")).toBeVisible();

  // "Use default": confirm first; Cancel changes nothing.
  await user.click(screen.getByRole("button", { name: "Use default" }));
  let confirm = await screen.findByRole("alertdialog", { name: "Change models folder" });
  expect(confirm).toHaveTextContent("Changing the models folder restarts the engine.");
  await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(desktop.setModelsDir).not.toHaveBeenCalled();

  // "Choose folder…": the native picker, then the same confirmation, then the change.
  await user.click(screen.getByRole("button", { name: "Choose folder…" }));
  expect(dialog.open).toHaveBeenCalledWith(expect.objectContaining({ directory: true, multiple: false, title: "Choose models folder" }));
  confirm = await screen.findByRole("alertdialog", { name: "Change models folder" });
  await user.click(within(confirm).getByRole("button", { name: "Change folder" }));
  await waitFor(() => expect(desktop.setModelsDir).toHaveBeenCalledWith("/Volumes/Big/models"));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  // The folder is read again after the change (call order, not a count, so StrictMode double effects do not matter).
  expect(desktop.getModelsDir.mock.invocationCallOrder.at(-1)).toBeGreaterThan(desktop.setModelsDir.mock.invocationCallOrder[0]);

  await user.click(screen.getByRole("button", { name: "Use default" }));
  await user.click(within(await screen.findByRole("alertdialog", { name: "Change models folder" })).getByRole("button", { name: "Change folder" }));
  await waitFor(() => expect(desktop.setModelsDir).toHaveBeenLastCalledWith(null));
});
it("copies a report without the token", async () => {
  const { user } = renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  await screen.findByRole("list", { name: "Issues" }); // the button is disabled until the snapshot loads
  // userEvent.setup() (inside renderApp) installs its clipboard stub on navigator, so spy after rendering.
  const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
  await user.click(screen.getByRole("button", { name: "Copy report" }));
  expect(writeText).toHaveBeenCalledOnce();
  const report = writeText.mock.calls[0][0];
  expect(JSON.parse(report)).toMatchObject({ sidecar: { state: "ready", port: 5000 }, health: { ok: true }, capabilities: { ok: true } });
  expect(report).not.toContain('"token"');
  expect(report).not.toContain("ws://"); // no connection details either
  expect(await screen.findByText("Report copied")).toBeVisible(); // the success toast (AppShell's ToastViewport)
});
it("shows diagnostics in Vietnamese", async () => {
  renderApp({ route: "/diagnostics", api: diagnosticsApi(), locale: "vi" });
  expect(await screen.findByRole("heading", { level: 1, name: translateIn("vi", "diagnostics.page.title") })).toBeVisible();
  const issues = await screen.findByRole("list", { name: translateIn("vi", "diagnostics.sections.issues") });
  expect(within(issues).getByText(translateIn("vi", "diagnostics.issueAction.FFMPEG_MISSING"))).toBeVisible();
});
it("shows which device OCR and speech use, and installs the NVIDIA GPU pack on request", async () => {
  const gpu = {
    nvidia_gpu: "NVIDIA GeForce RTX 3060 Laptop GPU, 6 GB",
    ocr: { device: "directml", detail: "DirectML (high-performance adapter)" },
    asr: { device: "cpu", detail: "cublas64_12.dll not found; install the NVIDIA GPU pack" },
    cuda_pack: { status: "not_installed" as const, offered: true },
  };
  let packReady = false;
  const installedPack = { status: "ready", offered: true } as const;
  const api = createMockApi()
    .on("GET", "/health", health)
    .on("GET", "/capabilities", () => ({
      ...capabilities,
      platform: "windows",
      gpu: packReady
        ? { ...gpu, asr: { device: "cuda", detail: "cuBLAS from GPU pack" }, cuda_pack: installedPack }
        : gpu,
    }))
    .on("GET", "/gpu-pack", () => {
      packReady = true;
      return installedPack;
    })
    .on("POST", "/gpu-pack/install", { status: "installing", offered: true });
  const { user } = renderApp({ route: "/diagnostics", api });
  const section = await screen.findByRole("region", { name: "GPU acceleration" });
  expect(within(section).getByText("Text recognition runs on").nextElementSibling).toHaveTextContent("GPU (DirectML)");
  expect(within(section).getByText("Speech recognition runs on").nextElementSibling).toHaveTextContent("CPU");
  expect(within(section).getByText("cublas64_12.dll not found; install the NVIDIA GPU pack")).toBeVisible();
  await user.click(within(section).getByRole("button", { name: "Install GPU pack" }));
  await waitFor(() => expect(api.calls.some((c) => c.method === "POST" && c.path === "/gpu-pack/install")).toBe(true));
  expect(await within(section).findByText("Installing…")).toBeVisible();
  expect(within(section).queryByRole("button", { name: "Install GPU pack" })).toBeNull();
  expect(await within(section).findByText("Installed", {}, { timeout: 4000 })).toBeVisible();
  expect(await within(section).findByText("GPU (CUDA)")).toBeVisible();
  expect(api.calls.filter((call) => call.path === "/gpu-pack")).toHaveLength(1);
});
it("hides the GPU pack row when the build or the PC cannot use it", async () => {
  const gpu = {
    nvidia_gpu: null,
    ocr: { device: "cpu", detail: "macOS: OCR runs on the CPU" },
    asr: { device: "cpu", detail: "macOS: CTranslate2 has no GPU backend" },
    cuda_pack: { status: "unsupported" as const, offered: false, detail: "Only the Windows app uses the NVIDIA GPU pack." },
  };
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, gpu }) });
  const section = await screen.findByRole("region", { name: "GPU acceleration" });
  expect(within(section).getByText("macOS: OCR runs on the CPU")).toBeVisible();
  expect(within(section).queryByText("NVIDIA GPU pack")).toBeNull();
  expect(within(section).queryByRole("button")).toBeNull();
});
it("re-enables DirectML after the crash guard turned it off", async () => {
  const reason = "The engine stopped during DirectML OCR twice in a row; OCR stays on the CPU until DirectML is re-enabled in Diagnostics";
  const gpu = {
    nvidia_gpu: "NVIDIA GeForce RTX 3060, 6 GB",
    ocr_directml_disabled: reason,
    ocr: { device: "cpu", detail: reason },
    asr: { device: "cuda", detail: "cuBLAS from GPU pack" },
    cuda_pack: { status: "ready" as const, offered: true },
  };
  const api = createMockApi()
    .on("GET", "/health", health)
    .on("GET", "/capabilities", { ...capabilities, platform: "windows", gpu })
    .on("POST", "/gpu/directml/reset", null);
  const { user } = renderApp({ route: "/diagnostics", api });
  const section = await screen.findByRole("region", { name: "GPU acceleration" });
  await user.click(within(section).getByRole("button", { name: "Re-enable DirectML" }));
  await waitFor(() => expect(api.calls.some((c) => c.method === "POST" && c.path === "/gpu/directml/reset")).toBe(true));
});
it("does not offer to re-enable DirectML when the environment forces the CPU", async () => {
  const gpu = {
    nvidia_gpu: null,
    ocr_directml_disabled: "FRAMEFLOW_FORCE_CPU_OCR=1 is set",
    ocr: { device: "cpu", detail: "FRAMEFLOW_FORCE_CPU_OCR=1 is set" },
    asr: { device: "cpu", detail: null },
    cuda_pack: { status: "unsupported" as const, offered: false },
  };
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, platform: "windows", gpu }) });
  const section = await screen.findByRole("region", { name: "GPU acceleration" });
  expect(within(section).queryByRole("button", { name: "Re-enable DirectML" })).toBeNull();
});
