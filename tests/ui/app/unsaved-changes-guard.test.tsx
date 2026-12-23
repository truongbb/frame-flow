import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { Link, RouterProvider, createMemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { BridgeProvider } from "@/app/providers";
import { LeaveBlockedError, useUnsavedChangesGuard } from "@/app/useUnsavedChangesGuard";
import { LocaleProvider } from "@/i18n";
import { createFakeNative } from "../support/fake-native";

function setup({ dirty = true, save = vi.fn(() => Promise.resolve()) } = {}) {
  const discard = vi.fn();
  let closeHandler: ((e: { preventDefault(): void }) => void | Promise<void>) | null = null;
  const native = createFakeNative({ onCloseRequested: (h) => { closeHandler = h; return Promise.resolve(() => undefined); }, destroyWindow: vi.fn(() => Promise.resolve()) });
  function Studio() {
    const { dialog } = useUnsavedChangesGuard({ dirty, save, discard });
    return <>{dialog}<Link to="/other">Leave</Link><Link to="/studio?panel=audio">Audio panel</Link></>;
  }
  const router = createMemoryRouter([{ path: "/studio", element: <Studio /> }, { path: "/other", element: <p>Other page</p> }], { initialEntries: ["/studio"] });
  render(<BridgeProvider native={native}><LocaleProvider initialLocale="en"><RouterProvider router={router} /></LocaleProvider></BridgeProvider>);
  return { user: userEvent.setup(), router, save, discard, native, close: async () => { const e = { preventDefault: vi.fn() }; await act(async () => { await closeHandler!(e); }); return e; } };
}

describe("in-app navigation", () => {
  it("navigates without asking when clean", async () => {
    const s = setup({ dirty: false });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    expect(await screen.findByText("Other page")).toBeVisible();
  });
  it("never asks for a search-only change such as switching panels", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Audio panel" }));
    await waitFor(() => expect(s.router.state.location.search).toBe("?panel=audio"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("Stay keeps the page", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Stay" }));
    expect(s.router.state.location.pathname).toBe("/studio");
  });
  it("Save and leave saves, then navigates", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    expect(await screen.findByText("Other page")).toBeVisible();
    expect(s.save).toHaveBeenCalledTimes(1);
  });
  it("Discard drops the drafts, then navigates", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Discard" }));
    expect(await screen.findByText("Other page")).toBeVisible();
    expect(s.discard).toHaveBeenCalledTimes(1);
  });
  it("a failed save keeps the user on the page with the dialog closed", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new Error("conflict"))) });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(s.router.state.location.pathname).toBe("/studio");
  });
});

describe("window close", () => {
  it.each([["Save and close"], ["Discard and close"]] as const)("a close requested while the leave dialog is open wins: the dialog switches to closing and %s closes the window", async (choice) => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await screen.findByRole("alertdialog");
    const e = await s.close();
    expect(e.preventDefault).toHaveBeenCalled();
    await s.user.click(await screen.findByRole("button", { name: choice }));
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
    expect(s.router.state.location.pathname).toBe("/studio");
  });
  it("lets a clean close through", async () => {
    const s = setup({ dirty: false });
    const e = await s.close();
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("prevents a dirty close, then Discard and close destroys the window", async () => {
    const s = setup();
    const e = await s.close();
    expect(e.preventDefault).toHaveBeenCalled();
    await s.user.click(await screen.findByRole("button", { name: "Discard and close" }));
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
    expect(s.discard).toHaveBeenCalled();
  });
  it("Save and close saves first, then destroys the window", async () => {
    const ok = setup();
    await ok.close();
    await ok.user.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(ok.native.destroyWindow).toHaveBeenCalled());
    expect(ok.save).toHaveBeenCalled();
  });
  it("Save and close waits for the save before destroying the window", async () => {
    let resolveSave!: () => void;
    const s = setup({ save: vi.fn(() => new Promise<void>((r) => { resolveSave = r; })) });
    await s.close();
    await s.user.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(s.save).toHaveBeenCalled());
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
    await act(async () => { resolveSave(); });
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
  });
  it("a window close during Save and leave is kept and closes the window once the save succeeds", async () => {
    let resolveSave!: () => void;
    const s = setup({ save: vi.fn(() => new Promise<void>((r) => { resolveSave = r; })) });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    const e = await s.close();
    expect(e.preventDefault).toHaveBeenCalled();
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
    await act(async () => { resolveSave(); });
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("does not destroy the window when Save and close fails", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new Error("disk full"))) });
    await s.close();
    await s.user.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
  });
});

describe("a save that must wait for the user", () => {
  it("a save that throws LeaveBlockedError keeps the dialog open with its message and stays", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new LeaveBlockedError("Add the transcript first."))) });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Add the transcript first.");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(s.router.state.location.pathname).toBe("/studio");
    await s.user.click(screen.getByRole("button", { name: "Discard" }));
    expect(await screen.findByText("Other page")).toBeVisible();
    expect(s.discard).toHaveBeenCalledTimes(1);
  });
  it("a blocked Save and close keeps the window open and the close wording", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new LeaveBlockedError("Add the transcript first."))) });
    const e = await s.close();
    expect(e.preventDefault).toHaveBeenCalled();
    await s.user.click(await screen.findByRole("button", { name: "Save and close" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Add the transcript first.");
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
    await s.user.click(screen.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();                                          // the message is cleared with the dialog
    await s.close();
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("a window close queued during a blocked Save and leave switches the dialog to closing", async () => {
    let rejectSave!: (e: Error) => void;
    const s = setup({ save: vi.fn(() => new Promise<void>((_, reject) => { rejectSave = reject; })) });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    expect((await s.close()).preventDefault).toHaveBeenCalled();
    await act(async () => { rejectSave(new LeaveBlockedError("Add the transcript first.")); });
    expect(await screen.findByRole("alert")).toHaveTextContent("Add the transcript first.");
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
    await s.user.click(screen.getByRole("button", { name: "Discard and close" }));
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
    expect(s.router.state.location.pathname).toBe("/studio");
  });
  it("clears the message when a new save starts", async () => {
    const save = vi.fn(() => Promise.resolve());
    save.mockRejectedValueOnce(new LeaveBlockedError("Add the transcript first."));
    let resolveSave!: () => void;
    save.mockImplementationOnce(() => new Promise<void>((r) => { resolveSave = r; }));
    const s = setup({ save });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    await screen.findByRole("alert");
    await s.user.click(screen.getByRole("button", { name: "Save and leave" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await act(async () => { resolveSave(); });
    expect(await screen.findByText("Other page")).toBeVisible();
  });
});

it("grants the window close/destroy permissions the listener needs", () => {
  const cap = JSON.parse(readFileSync(resolve(process.cwd(), "src-tauri/capabilities/default.json"), "utf8"));
  expect(cap.permissions).toEqual(expect.arrayContaining(["core:window:allow-destroy", "core:window:allow-close"]));
});
