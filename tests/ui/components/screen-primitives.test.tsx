import { useState } from "react";
import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { LoadingState } from "@/components/app/LoadingState";
import { setActiveLocale, translateIn } from "@/i18n";
import { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Pagination } from "@/lib/ui/Pagination";
import { renderWithLocale } from "../support/render-with-locale";

// Pass-through spy on notify, so a test can count the toasts ErrorBanner asks for.
const notifySpy = vi.hoisted(() => vi.fn());
vi.mock("@/lib/ui/notifications", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/ui/notifications")>();
  return { ...actual, notify: (...args: Parameters<typeof actual.notify>) => { notifySpy(...args); actual.notify(...args); } };
});

describe("ErrorBanner", () => {
  it("shows the translated headline for a known code and keeps the engine text visible", () => {
    const err = new ApiError("Folder /x is not writable", { status: 422, code: "PROJECT_ROOT_INVALID", diagnosticId: "d-1" });
    renderWithLocale(<ErrorBanner error={err} />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText(translateIn("en", "errors.PROJECT_ROOT_INVALID"))).toBeVisible();
    expect(within(alert).getByText("Folder /x is not writable")).toBeVisible();
    expect(within(alert).getByText("d-1")).toBeVisible();
  });
  it("shows the raw text for an unknown code", () => {
    renderWithLocale(<ErrorBanner error={new ApiError("Quantum flux", { status: 500, code: "BRAND_NEW_CODE" as never })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Quantum flux");
  });
  it("offers Try again and Dismiss, in Vietnamese too", async () => {
    const onRetry = vi.fn(), onDismiss = vi.fn();
    const { user } = renderWithLocale(<ErrorBanner error={new ApiError("x", { status: 500, code: "INTERNAL_ERROR" })} onRetry={onRetry} onDismiss={onDismiss} />, { locale: "vi" });
    await user.click(screen.getByRole("button", { name: translateIn("vi", "common.retry") }));
    await user.click(screen.getByRole("button", { name: translateIn("vi", "common.screens.dismiss") }));
    expect(onRetry).toHaveBeenCalledOnce(); expect(onDismiss).toHaveBeenCalledOnce();
  });
  it("hides the engine-detail line when the engine text is just the code", () => {
    renderWithLocale(<ErrorBanner error={new ApiError("INVALID_STATE_TRANSITION", { status: 409, code: "INVALID_STATE_TRANSITION" })} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(translateIn("en", "errors.INVALID_STATE_TRANSITION"));
    expect(alert.querySelector('[data-slot="engine-detail"]')).toBeNull();
    expect(alert).not.toHaveTextContent("INVALID_STATE_TRANSITION");
  });
  it("headlines a client-side error (status 0) with its own message, not the engine failure copy", () => {
    notifySpy.mockClear();
    renderWithLocale(<ErrorBanner error={new ApiError("Save the source first.", { status: 0, code: "INTERNAL_ERROR" })} />);
    const alert = screen.getByRole("alert");
    expect(alert.querySelector("p")).toHaveTextContent("Save the source first.");
    expect(alert).not.toHaveTextContent(translateIn("en", "errors.INTERNAL_ERROR"));
    expect(alert.querySelector('[data-slot="engine-detail"]')).toBeNull();
    expect(notifySpy).toHaveBeenCalledWith("Save the source first.", "error");
  });
  it("toasts once per error, not again when the locale changes", () => {
    notifySpy.mockClear();
    renderWithLocale(<ErrorBanner error={new ApiError("x", { status: 500, code: "INTERNAL_ERROR" })} />);
    expect(notifySpy).toHaveBeenCalledOnce();
    act(() => setActiveLocale("vi"));
    expect(screen.getByRole("alert")).toHaveTextContent(translateIn("vi", "errors.INTERNAL_ERROR"));
    expect(notifySpy).toHaveBeenCalledOnce();
  });
});
describe("ConfirmDialog", () => {
  it("ignores Escape while pending", async () => {
    const onCancel = vi.fn();
    const { user } = renderWithLocale(<ConfirmDialog open pending title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={onCancel} />);
    expect(screen.getByRole("alertdialog", { name: "Delete preset" })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(onCancel).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Delete preset" })).toBeDisabled();
  });
  it("with onBackground shows a progress row, swaps Cancel for Run in background and sends Escape there", async () => {
    const onCancel = vi.fn(), onBackground = vi.fn();
    const { user } = renderWithLocale(<ConfirmDialog open pending pendingLabel="Deleting…" pendingText="Deleting… this can take a few minutes" backgroundHint="You will get a notification" title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={onCancel} onBackground={onBackground} />);
    const dialog = screen.getByRole("alertdialog", { name: "Delete preset" });
    expect(within(dialog).getByRole("status")).toHaveTextContent("Deleting… this can take a few minutes");
    expect(within(dialog).getByRole("button", { name: "Deleting…" })).toBeDisabled();
    expect(within(dialog).queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(within(dialog).getByText("You will get a notification")).toBeVisible();
    await user.keyboard("{Escape}");
    expect(onBackground).toHaveBeenCalledOnce();
    await user.click(within(dialog).getByRole("button", { name: "Run in background" }));
    expect(onBackground).toHaveBeenCalledTimes(2);
    expect(onCancel).not.toHaveBeenCalled();
  });
  it("shows a failed action as an alert only once it is no longer pending", () => {
    const error = new ApiError("Cancel running jobs first.", { status: 409, code: "PROJECT_BUSY" });
    const { rerender } = renderWithLocale(<ConfirmDialog open pending error={error} errorTitle="Could not delete" title="Delete preset" message="m" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={vi.fn()} onBackground={vi.fn()} />);
    expect(screen.queryByRole("alert")).toBeNull();
    rerender(<ConfirmDialog open error={error} errorTitle="Could not delete" errorAction={<a href="#x">Open batch</a>} title="Delete preset" message="m" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={vi.fn()} onBackground={vi.fn()} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Could not delete");
    expect(alert).toHaveTextContent("Cancel running jobs first.");
    expect(within(alert).getByRole("link", { name: "Open batch" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Delete preset" })).toBeEnabled();
  });
  it("confirms on its button and cancels on Escape when idle", async () => {
    const onCancel = vi.fn(), onConfirm = vi.fn();
    const { user } = renderWithLocale(<ConfirmDialog open title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={onConfirm} onCancel={onCancel} />);
    await user.click(screen.getByRole("button", { name: "Delete preset" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalledOnce();
  });
  it("returns focus to the element that opened it on Cancel or Escape", async () => {
    function Host() {
      const [open, setOpen] = useState(false);
      return <>
        <button type="button" onClick={() => setOpen(true)}>Delete…</button>
        <ConfirmDialog open={open} title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={() => setOpen(false)} />
      </>;
    }
    const { user } = renderWithLocale(<Host />);
    const opener = screen.getByRole("button", { name: "Delete…" });
    await user.click(opener);
    await user.click(within(screen.getByRole("alertdialog", { name: "Delete preset" })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(opener).toHaveFocus());
    await user.click(opener);
    expect(screen.getByRole("alertdialog", { name: "Delete preset" })).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(opener).toHaveFocus());
  });
});
describe("Pagination", () => {
  it("summarises the range and pages, and clamps the page size", async () => {
    const onPage = vi.fn(), onPageSize = vi.fn();
    const { user } = renderWithLocale(<Pagination noun="batches" page={1} pageSize={20} total={41} onPage={onPage} onPageSize={onPageSize} />);
    expect(screen.getByRole("navigation", { name: "batches pages" })).toBeVisible();
    expect(screen.getByText("1–20 of 41 batches")).toBeVisible();
    expect(screen.getByText("Page 1 of 3")).toBeVisible();
    expect(screen.getByRole("button", { name: "First page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(onPage).toHaveBeenCalledWith(2);
    const size = screen.getByRole("textbox", { name: "Rows per page" });
    await user.clear(size); await user.type(size, "500{Enter}");
    expect(onPageSize).toHaveBeenCalledWith(200);
  });
  it("speaks Vietnamese in vi", () => {
    renderWithLocale(<Pagination noun="lô" page={1} pageSize={20} total={41} onPage={vi.fn()} onPageSize={vi.fn()} />, { locale: "vi" });
    expect(screen.getByText(translateIn("vi", "common.screens.pagination.page", { page: 1, pages: 3 }))).toBeVisible();
  });
});
it("LoadingState announces its label", () => {
  renderWithLocale(<LoadingState label="Opening project…" />);
  expect(screen.getByRole("status")).toHaveTextContent("Opening project…");
});
