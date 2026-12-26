import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { UpdateSection } from "@/features/settings/UpdateSection";
import { useAppUpdate } from "@/lib/updates";
import { LocaleProvider } from "@/i18n";

const invoke = vi.fn();
beforeEach(() => {
  Object.defineProperty(window, "__TAURI_INTERNALS__", { configurable: true, value: { invoke, transformCallback: () => 1 } });
  invoke.mockReset();
  invoke.mockResolvedValue({ configured: true, current_version: "0.1.0", version: "0.2.0", notes: null, downloaded: true });
  useAppUpdate.setState({ info: { configured: true, current_version: "0.1.0", version: "0.2.0", notes: null, downloaded: true }, phase: "idle", progress: null, error: null, checked: true, autoCheck: false });
});

it("requires confirmation before installing and restarting the application", async () => {
  render(<LocaleProvider initialLocale="en"><UpdateSection /></LocaleProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Install and restart" }));
  const dialog = await screen.findByRole("alertdialog", { name: "Install update" });
  expect(within(dialog).getByText(/Save any work first/)).toBeVisible();
  expect(invoke.mock.calls.some(([command]) => command === "install_app_update")).toBe(false);
  fireEvent.click(within(dialog).getByRole("button", { name: "Install and restart" }));
  expect(invoke.mock.calls.some(([command]) => command === "install_app_update")).toBe(true);
});

it("explains a verification failure and offers the official installer", async () => {
  useAppUpdate.setState({ info: { configured: true, current_version: "0.1.0", version: "0.2.0", notes: null, downloaded: false }, initialized: true });
  invoke.mockRejectedValue("UPDATE_SIGNATURE_INVALID");
  render(<LocaleProvider initialLocale="en"><UpdateSection /></LocaleProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Download update" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("https://github.com/truongbb/frame-flow/releases/latest");
  expect(alert).toHaveTextContent(/signature could not be verified/);
  expect(alert).toHaveTextContent(/nothing was installed/);
  expect(invoke.mock.calls.some(([command]) => command === "install_app_update")).toBe(false);
});
