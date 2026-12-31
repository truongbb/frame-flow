import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

describe("workspace deletion", () => {
  it("requires confirmation before deleting a project and refreshes the library", async () => {
    let removed = false;
    const api = createMockApi()
      .on("GET", "/projects", () => removed ? [] : [fx.project()])
      .on("DELETE", "/projects/p1?delete_files=true", () => { removed = true; return { deleted: true, cleanup_pending: false }; });
    const { user } = renderApp({ route: "/", api });
    const deleteButton = await screen.findByRole("button", { name: "Delete project Alpha" });
    await user.hover(deleteButton);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Delete project Alpha");
    await user.click(deleteButton);
    let dialog = screen.getByRole("alertdialog", { name: "Delete project?" });
    expect(dialog).toHaveTextContent("This cannot be undone");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Delete project Alpha" }));
    dialog = screen.getByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete and remove files" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: "Open Alpha" })).toBeNull());
    expect(api.calls.find((c) => c.method === "DELETE")).toMatchObject({ projectId: "p1", path: "/projects/p1?delete_files=true" });
  });

  it("returns focus to the delete button when the confirmation is cancelled", async () => {
    const api = createMockApi().on("GET", "/projects", [fx.project()]);
    const { user } = renderApp({ route: "/", api });
    const deleteButton = await screen.findByRole("button", { name: "Delete project Alpha" });
    await user.click(deleteButton);
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() => expect(deleteButton).toHaveFocus());
  });

  it("deletes a batch from the project table and removes its row", async () => {
    let removed = false;
    const api = createMockApi().on("GET", "/projects/p1", fx.project())
      .on("GET", "/projects/p1/batches?limit=20&offset=0", () => ({ items: removed ? [] : [fx.batchRow()], total: removed ? 0 : 1, next_cursor: null }))
      .on("DELETE", "/batches/b1?delete_files=true", () => { removed = true; return { deleted: true, cleanup_pending: false }; });
    const { user } = renderApp({ route: "/projects/p1", api });
    await user.click(await screen.findByRole("button", { name: "Delete batch Batch 1" }));
    await user.click(within(screen.getByRole("alertdialog", { name: "Delete batch?" })).getByRole("button", { name: "Delete and remove files" }));
    await screen.findByText("No batches yet");
    expect(api.calls.find((c) => c.method === "DELETE")).toMatchObject({ projectId: "p1", path: "/batches/b1?delete_files=true" });
  });

  it("keeps the confirmation and error visible when running jobs prevent deletion", async () => {
    const api = createMockApi().on("GET", "/projects", [fx.project()])
      .fail("DELETE", "/projects/p1?delete_files=true", { status: 409, code: "PROJECT_BUSY", message: "Cancel running and queued jobs before deleting this batch or project" });
    const { user } = renderApp({ route: "/", api });
    await user.click(await screen.findByRole("button", { name: "Delete project Alpha" }));
    const dialog = screen.getByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete and remove files" }));
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("Could not delete");
    expect(alert).toHaveTextContent("Cancel running and queued jobs");
    expect(within(alert).getByRole("link", { name: "Open project" })).toBeVisible();
    // The pending state ended: the buttons are back to normal so the user can retry.
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(within(dialog).getByRole("button", { name: "Delete and remove files" })).toBeEnabled();
    // The modal confirmation hides the page from assistive technology; the project is still listed behind it.
    expect(screen.getByRole("link", { name: "Open Alpha", hidden: true })).toBeVisible();
  });

  it("runs a batch delete in the background and still refreshes the table when it finishes", async () => {
    let removed = false;
    const api = createMockApi().on("GET", "/projects/p1", fx.project())
      .on("GET", "/projects/p1/batches?limit=20&offset=0", () => ({ items: removed ? [] : [fx.batchRow()], total: removed ? 0 : 1, next_cursor: null }));
    const pending = api.defer("DELETE", "/batches/b1?delete_files=true");
    const { user } = renderApp({ route: "/projects/p1", api });
    await user.click(await screen.findByRole("button", { name: "Delete batch Batch 1" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete batch?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete and remove files" }));
    expect(await within(dialog).findByRole("status")).toHaveTextContent("Deleting… this can take a few minutes");
    await user.click(within(dialog).getByRole("button", { name: "Run in background" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    removed = true;
    pending.resolve({ deleted: true, cleanup_pending: false });
    await screen.findByText("No batches yet");
    expect(api.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });
});
