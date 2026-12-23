import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { JobActions } from "@/features/jobs/JobActions";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";

beforeEach(() => useSyncStore.getState().reset());
const posts = (api: ReturnType<typeof createMockApi>) => api.calls.filter((c) => c.method === "POST");

describe("JobActions", () => {
  it("tracks a replacement TTS retry and sends cancel to that job", async () => {
    const api = createMockApi().on("POST", "/jobs/j1/retry", fx.jobView({ id: "replacement", state: "queued" }))
      .on("POST", "/jobs/replacement/cancel", fx.jobView({ id: "replacement", state: "cancelled", revision: 2 }));
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, api);
    await user.click(screen.getByRole("button", { name: "Retry failed step" }));
    await user.click(await screen.findByRole("button", { name: "Cancel processing" }));
    await user.click(within(screen.getByRole("alertdialog", { name: "Cancel processing?" })).getByRole("button", { name: "Cancel processing" }));
    expect(posts(api).map((c) => c.path)).toEqual(["/jobs/j1/retry", "/jobs/replacement/cancel"]);
  });
  it("does not send an outcome_unknown retry until the possible charge is acknowledged", async () => {
    const api = createMockApi().on("POST", "/jobs/j1/retry", fx.jobView({ revision: 4, state: "queued" }));
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="waiting_review" errorCode="PROVIDER_OUTCOME_UNKNOWN" />, api);
    await user.click(screen.getByRole("button", { name: "Retry failed step" }));
    const dialog = screen.getByRole("dialog", { name: "Retry may charge again" });
    expect(dialog).toHaveTextContent("The provider may already have processed and billed this request. Retrying sends it again.");
    const confirm = within(dialog).getByRole("button", { name: "Retry" });
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    expect(posts(api)).toHaveLength(0);
    await user.click(within(dialog).getByLabelText("I understand this request may be charged again"));
    await user.click(confirm);
    expect(posts(api)).toEqual([expect.objectContaining({ path: "/jobs/j1/retry", body: { acknowledge_possible_charge: true }, projectId: "p1" })]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
  it("sends exactly one retry on double click", async () => {
    const api = createMockApi();
    const d = api.defer("POST", "/jobs/j1/retry");
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, api);
    await user.dblClick(screen.getByRole("button", { name: "Retry failed step" }));
    expect(posts(api)).toHaveLength(1);
    d.resolve(fx.jobView({ revision: 5, state: "queued" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry failed step" })).toBeNull());
    expect(posts(api)).toHaveLength(1);
  });
  it("retries a normal failed job without a dialog and acknowledge false", async () => {
    const api = createMockApi().on("POST", "/jobs/j1/retry", fx.jobView({ revision: 3, state: "queued" }));
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, api);
    await user.click(screen.getByRole("button", { name: "Retry failed step" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts(api)[0].body).toEqual({ acknowledge_possible_charge: false });
  });
  it("opens the acknowledgement dialog when the server answers ACKNOWLEDGEMENT_REQUIRED", async () => {
    const api = createMockApi().fail("POST", "/jobs/j1/retry", { status: 409, code: "ACKNOWLEDGEMENT_REQUIRED" });
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, api);
    await user.click(screen.getByRole("button", { name: "Retry failed step" }));
    expect(await screen.findByRole("dialog", { name: "Retry may charge again" })).toBeVisible();
  });
  it("requires confirmation before cancelling and keeps the process when dismissed", async () => {
    const api = createMockApi().on("POST", "/jobs/j1/cancel", fx.jobView({ revision: 7, state: "cancelled" }));
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="running" />, api);
    await user.click(screen.getByRole("button", { name: "Cancel processing" }));
    expect(posts(api)).toHaveLength(0);
    await user.click(within(screen.getByRole("alertdialog", { name: "Cancel processing?" })).getByRole("button", { name: "Keep running" }));
    expect(posts(api)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Cancel processing" }));
    await user.click(within(screen.getByRole("alertdialog", { name: "Cancel processing?" })).getByRole("button", { name: "Cancel processing" }));
    await waitFor(() => expect(useSyncStore.getState().jobs.j1.state).toBe("cancelled"));
    expect(posts(api)[0]).toMatchObject({ path: "/jobs/j1/cancel", projectId: "p1" });
  });
  it("shows Open folder only for completed jobs with an output folder and calls revealInFolder", async () => {
    const native = createFakeNative();
    const { user, rerender } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="running" outputFolder="outputs/s1" />, createMockApi(), native);
    expect(screen.queryByRole("button", { name: "Open folder" })).toBeNull();
    rerender(<JobActions projectId="p1" jobId="j2" state="completed" outputFolder="outputs/s1" />);
    await user.click(await screen.findByRole("button", { name: "Open folder" }));
    expect(native.revealed[0]).toEqual(["p1", "outputs/s1"]);
  });
  it("shows the error message and diagnostic id when cancel fails", async () => {
    const api = createMockApi().fail("POST", "/jobs/j1/cancel", { status: 409, code: "INVALID_STATE_TRANSITION", message: "Job already finished" });
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="running" />, api);
    await user.click(screen.getByRole("button", { name: "Cancel processing" }));
    await user.click(within(screen.getByRole("alertdialog", { name: "Cancel processing?" })).getByRole("button", { name: "Cancel processing" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Job already finished");
    expect(alert).toHaveTextContent("diag-test-1");
    // The banner sits on its own line under the buttons, not inside their non-wrapping row.
    const row = screen.getByRole("button", { name: "Cancel processing" }).parentElement!;
    expect(row).not.toContainElement(alert);
    expect(row.parentElement).toContainElement(alert);
  });
  it("explains the icon actions with tooltips", async () => {
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, createMockApi());
    await user.hover(screen.getByRole("button", { name: "Retry failed step" }));
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Retry failed step");
  });
  it("returns focus to the retry button when the acknowledgement is cancelled", async () => {
    const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="waiting_review" errorCode="PROVIDER_OUTCOME_UNKNOWN" />, createMockApi());
    const retry = screen.getByRole("button", { name: "Retry failed step" });
    await user.click(retry);
    await user.click(within(screen.getByRole("dialog", { name: "Retry may charge again" })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(retry).toHaveFocus());
  });
});
