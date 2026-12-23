import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { BatchCreate } from "@/lib/api/types";
import { translateIn } from "@/i18n";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const URL1 = "https://www.bilibili.com/video/BV1x";
function intakeApi(): MockApi {
  return createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/presets", [fx.preset({ id: "pr1", name: "Douyin 9:16" })])
    .on("GET", "/batches/b1", fx.batchView());
}
const row = (n: number) => screen.getByRole("row", { name: `Row ${n}` });

describe("batch intake", () => {
  it("validates pasted links per row and blocks start until invalid rows are removed", async () => {
    const { user } = renderApp({ route: "/projects/p1/batches/new", api: intakeApi() });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://example.com/v\n${URL1}`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    expect(row(2)).toHaveTextContent("Only Bilibili, Douyin or RedNote links are supported");
    expect(row(3)).toHaveTextContent("Duplicate of row 1");
    const start = screen.getByRole("button", { name: "Download all" });
    expect(start).toBeDisabled();
    await user.click(within(row(3)).getByRole("button", { name: "Remove row 3" }));
    await user.click(within(row(2)).getByRole("button", { name: "Remove row 2" }));
    expect(start).toBeEnabled();
  });
  it("adds picked video files as file rows", async () => {
    const native = createFakeNative({ pickVideoFiles: () => Promise.resolve(["/v/a.MP4", "/v/b.txt"]) });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api: intakeApi(), native });
    await user.click(await screen.findByRole("button", { name: "Add video files…" }));
    expect(await screen.findByRole("row", { name: "Row 1" })).toHaveTextContent("Ready");
    expect(row(2)).toHaveTextContent("Unsupported file type");
  });
  it("creates the batch with SourceInput values and the selected preset, then starts it", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem({ index: 0 }), fx.intakeItem({ index: 1, source_id: "s2" })] })
      .on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] });
    const native = createFakeNative({ pickVideoFiles: () => Promise.resolve(["/v/a.MP4"]) });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api, native });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Add video files…" }));
    await screen.findByRole("row", { name: "Row 2" });
    await waitFor(() => expect(screen.getByRole("option", { name: "Douyin 9:16" })).toBeInTheDocument());
    await user.selectOptions(screen.getByLabelText("Pre-fill setup (optional)"), "pr1");
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
    const create = api.calls.find((c) => c.method === "POST" && c.path === "/projects/p1/batches")!;
    expect(create.body).toEqual({ name: null, inputs: [{ kind: "url", value: URL1 }, { kind: "file", value: "/v/a.MP4" }], preset_id: "pr1" });
    expect(create.projectId).toBe("p1");
    expect(api.calls.find((c) => c.path === "/batches/b1/start")).toMatchObject({ method: "POST", projectId: "p1" });
  });
  it("sends preset_id null for no preset", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect((api.calls.find((c) => c.path === "/projects/p1/batches")!.body as BatchCreate).preset_id).toBeNull();
  });
  it("shows per-row outcomes when every input is rejected and creates nothing", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", details: { items: [
      fx.intakeItem({ index: 0, outcome: "duplicate", source_id: null, existing_source_id: "s9" }),
      fx.intakeItem({ index: 1, outcome: "rejected", source_id: null, error_code: "SOURCE_REFERENCE_INVALID", message: "Not a video link" }),
    ] }, field_errors: { "body.inputs.1": ["Not a video link"] } });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://www.douyin.com/user/x`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    expect(await within(row(1)).findByText("Already in this project")).toBeVisible();
    expect(within(row(2)).getByText("That link or file is not a valid video source.")).toBeVisible();
    expect(api.calls.some((c) => c.path.endsWith("/start"))).toBe(false);
    expect(location()).toBe("/projects/p1/batches/new");
  });
  it("shows a rejected row's translated reason with the engine's specific cause under it, in Vietnamese", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", details: { items: [
      fx.intakeItem({ index: 0, outcome: "rejected", source_id: null, error_code: "SOURCE_REFERENCE_INVALID", message: "bilibili sources are disabled" }),
    ] }, field_errors: { "body.inputs.0": ["bilibili sources are disabled"] } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api, locale: "vi" });
    await user.type(await screen.findByLabelText(translateIn("vi", "batch.intake.paste")), URL1);
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.addLinks") }));
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.downloadAll") }));
    const rejected = screen.getByRole("row", { name: translateIn("vi", "batch.intake.rowLabel", { n: 1 }) });
    expect(await within(rejected).findByText(translateIn("vi", "errors.SOURCE_REFERENCE_INVALID"))).toBeVisible();
    expect(within(rejected).getByText("bilibili sources are disabled")).toBeVisible();
  });
  it("marks the row named by a body.inputs field error", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", field_errors: { "body.inputs.1.value": ["Too long"] } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://b23.tv/abc`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    expect(await within(row(2)).findByText("Too long")).toBeVisible();
  });
  it("navigates to review with the start error when start fails after create", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .fail("POST", "/batches/b1/start", { status: 409, code: "INVALID_STATE_TRANSITION", message: "Batch already started" });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
  });
  it("keeps an engine start failure labelled as an engine error after navigating to review", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .fail("POST", "/batches/b1/start", { status: 500, code: "INTERNAL_ERROR", message: "worker crashed" });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes("worker crashed"))).toBe(true));
    const alert = screen.getAllByRole("alert").find((a) => a.textContent?.includes("worker crashed"))!;
    expect(alert.querySelector("p")).toHaveTextContent(translateIn("en", "errors.INTERNAL_ERROR"));
    expect(alert.querySelector('[data-slot="engine-detail"]')).toHaveTextContent("worker crashed");
  });
});
