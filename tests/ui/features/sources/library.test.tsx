import { beforeEach, describe, expect, it } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { renderWithApi } from "../../support/render-with-api";
import { createMockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { SourceCard } from "@/features/sources/SourceCard";
import { useLocation } from "react-router";
import { translateIn } from "@/i18n";
import { formatUtc } from "@/i18n/format";

function CurrentPath() { return <output data-testid="current-path">{useLocation().pathname}</output>; }

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const BATCHES = "/projects/p1/batches?limit=20&offset=0";

describe("project batch library", () => {
  it("shows named batches and keeps source cards inside a batch", async () => {
    const batch = fx.batchRow();
    const api = createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [batch], total: 1, next_cursor: null });
    renderApp({ route: "/projects/p1", api });
    expect(await screen.findByRole("link", { name: "Batch 1" })).toHaveAttribute("href", "/projects/p1/batches/b1");
    expect(screen.getByRole("columnheader", { name: "Done" })).toBeVisible();
    expect(screen.getByRole("columnheader", { name: "Failed" })).toBeVisible();
    expect(screen.getByText("1–1 of 1 batches")).toBeVisible();
    expect(screen.queryByRole("article")).toBeNull();
    expect(api.calls.some((c) => c.path.includes("/sources"))).toBe(false);
  });
  it("pages by number, filters by name and status, and changes rows per page", async () => {
    const batch = fx.batchRow();
    const api = createMockApi().on("GET", "/projects/p1", fx.project())
      .on("GET", BATCHES, { items: [batch], total: 41, next_cursor: "c2" })
      .on("GET", "/projects/p1/batches?limit=20&offset=20", { items: [{ ...batch, id: "b2", name: "Second batch" }], total: 41, next_cursor: "c3" })
      .on("GET", "/projects/p1/batches?limit=20&offset=40", { items: [{ ...batch, id: "b3", name: "Last batch" }], total: 41, next_cursor: null })
      .on("GET", "/projects/p1/batches?limit=20&offset=0&search=Channel", { items: [{ ...batch, name: "Channel A" }], total: 1, next_cursor: null })
      .on("GET", "/projects/p1/batches?limit=20&offset=0&search=Channel&phase=failed", { items: [{ ...batch, name: "Channel B", phase: "failed" }], total: 1, next_cursor: null })
      .on("GET", "/projects/p1/batches?limit=50&offset=0&search=Channel&phase=failed", { items: [{ ...batch, name: "Channel B", phase: "failed" }], total: 1, next_cursor: null });
    const { user } = renderApp({ route: "/projects/p1", api });
    await screen.findByText("Batch 1");
    expect(screen.getByText("Page 1 of 3")).toBeVisible();
    expect(screen.getByRole("button", { name: "First page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByText("Second batch")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Last page" }));
    expect(await screen.findByText("Last batch")).toBeVisible();
    expect(screen.getByText("Page 3 of 3")).toBeVisible();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "First page" }));
    expect(await screen.findByText("Batch 1")).toBeVisible();
    await user.type(screen.getByRole("textbox", { name: "Search batches" }), "Channel");
    expect(await screen.findByText("Channel A")).toBeVisible();
    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by status" }), "failed");
    expect(await screen.findByText("Channel B")).toBeVisible();
    expect(within(screen.getByRole("table")).getByRole("cell", { name: "Failed" })).toBeVisible();
    const size = screen.getByRole("textbox", { name: "Rows per page" });
    await user.clear(size);
    await user.type(size, "50{Enter}");
    await waitFor(() => expect(api.calls.some((c) => c.path.includes("limit=50&offset=0"))).toBe(true));
    expect(localStorage.getItem("frameflow.pageSize.batches")).toBe("50");
  });
  it("opens a batch from anywhere on its row except the delete button", async () => {
    const api = createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [fx.batchRow({ phase: "downloaded" })], total: 1, next_cursor: null });
    const { user, location } = renderApp({ route: "/projects/p1", api });
    await user.click(await screen.findByRole("button", { name: "Delete batch Batch 1" }));
    const dialog = screen.getByRole("alertdialog");
    await user.click(within(dialog).getByRole("heading"));
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(location()).toBe("/projects/p1");
    await user.click(within(screen.getByRole("table")).getByRole("cell", { name: "Downloaded" }));
    expect(location()).toBe("/projects/p1/batches/b1");
  });
  it("counts rendered videos as done, not videos that only finished a step", async () => {
    const batch = fx.batchRow({ phase: "translating", input_count: 5, completed_count: 4, rendered_count: 2 });
    renderApp({ route: "/projects/p1", api: createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [batch], total: 1, next_cursor: null }) });
    const table = within(await screen.findByRole("table"));
    expect(table.getByRole("cell", { name: "Translating" })).toBeVisible();
    expect(table.getByRole("cell", { name: "2" })).toBeVisible();
    expect(table.queryByRole("cell", { name: "4" })).toBeNull();
  });
  it("orders the header actions: new batch, project folder, move, delete", async () => {
    renderApp({ route: "/projects/p1", api: createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [], total: 0, next_cursor: null }) });
    const add = await screen.findByRole("link", { name: "New batch" });
    const names = [...add.parentElement!.children].map((el) => el.textContent);
    expect(names).toEqual(["New batch", "Project folder", "Move", "Delete project"]);
  });
  it("shows the library in Vietnamese with localized dates", async () => {
    const batch = fx.batchRow();
    renderApp({ route: "/projects/p1", api: createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [batch], total: 1, next_cursor: null }), locale: "vi" });
    expect(await screen.findByRole("columnheader", { name: translateIn("vi", "library.table.done") })).toBeVisible();
    expect(screen.getByText(formatUtc(batch.created_at, "vi"))).toBeVisible();
  });
});

describe("source card", () => {

  it("opens pending subtitle approval from its compact Review icon", async () => {
    const summary = fx.sourceSummary({ active_extraction_status: "complete", pending_extraction_id: "e2", review: { state: "needs_attention", reasons: ["EXTRACTION_REPLACEMENT_PENDING"], job_kind: "extract", job_state: "waiting_review" } });
    const { user } = renderWithApi(<><SourceCard projectId="p1" summary={summary} /><CurrentPath /></>, createMockApi());
    const reviewButton = screen.getByRole("button", { name: "Review new subtitles" });
    expect(reviewButton.closest('[data-slot="card-status"]')).not.toBeNull();
    expect(within(screen.getByRole("article")).queryByRole("alert")).toBeNull();
    await user.click(reviewButton);
    expect(screen.getByTestId("current-path")).toHaveTextContent("/projects/p1/sources/s1/extraction");
  });

  it("can retry a failed download from its status line and blocks duplicate clicks", async () => {
    const job = fx.job({ kind: "download", state: "failed", error_code: "SOURCE_AUTH_REQUIRED" });
    const api = createMockApi();
    const pending = api.defer("POST", "/jobs/j1/retry");
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ setup_status: "failed", source: { source_status: "failed" }, current_job: job, review: { state: "failed", reasons: ["SOURCE_AUTH_REQUIRED"], job_id: job.id, job_kind: "download", job_state: "failed" } })} />, api);
    expect(screen.getByRole("button", { name: /Download.*[Ff]ailed/ })).toBeVisible();
    const retry = screen.getByRole("button", { name: "Retry Download" });
    expect(retry.closest('[data-slot="card-status"]')).not.toBeNull();
    expect(retry).toBeEnabled();
    await user.dblClick(retry);
    expect(retry).toBeDisabled();
    expect(api.calls.filter((c) => c.method === "POST")).toEqual([
      expect.objectContaining({ path: "/jobs/j1/retry", body: { acknowledge_possible_charge: false }, projectId: "p1" }),
    ]);
    pending.resolve(fx.jobView({ kind: "download", state: "queued", revision: 2 }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry Download" })).toBeNull());
    expect(screen.getByRole("progressbar")).toHaveAccessibleName(/Queued/);
  });
  it("shows a download retry error and allows another attempt", async () => {
    const job = fx.job({ kind: "download", state: "failed" });
    const summary = fx.sourceSummary({ source: { source_status: "failed" }, current_job: job, review: { state: "failed", job_id: job.id, job_kind: "download", job_state: "failed" } });
    const api = createMockApi().fail("POST", "/jobs/j1/retry", { status: 409, code: "INVALID_STATE_TRANSITION", message: "Download could not be queued" });
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} />, api);
    await user.click(screen.getByRole("button", { name: "Retry Download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Download could not be queued");
    expect(screen.getByRole("button", { name: "Retry Download" })).toBeEnabled();
    api.on("POST", "/jobs/j1/retry", fx.jobView({ kind: "download", state: "queued", revision: 2 }));
    await user.click(screen.getByRole("button", { name: "Retry Download" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry Download" })).toBeNull());
  });
  it.each(["TTS_LOCAL_OOM", "LOCAL_PROVIDER_UNAVAILABLE"])("shows the actual %s admission failure instead of implying storage is low", (code) => {
    const kind = code === "TTS_LOCAL_OOM" ? "tts" : "translate";
    const detail = `Local ${kind === "tts" ? "voice" : "translation"} paused: only 2.7 GiB of system memory is available; at least 4 GiB is required for this step. Close memory-heavy apps, then retry this step.`;
    const job = fx.job({ kind, state: "failed", error_code: code, error_detail: detail });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ setup_status: "failed", current_job: job, review: { state: "failed", reasons: [code], job_id: job.id, job_kind: kind, job_state: "failed" } })} />, createMockApi());
    expect(screen.getByRole("button", { name: `Problem: ${detail}` })).toBeVisible();
    expect(screen.queryByText(/memory, swap, or free storage is low/)).toBeNull();
  });
  it("uses the failed frontier job's detail when a newer preview job exists", () => {
    const detail = "Local voice paused: only 2.7 GiB of system memory is available; at least 4 GiB is required for this step.";
    const job = fx.job({ kind: "tts", state: "failed", error_code: "TTS_LOCAL_OOM", error_detail: detail });
    useSyncStore.getState().applyJobSnapshot(job);
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ setup_status: "failed", current_job: fx.job({ id: "preview1", kind: "preview_render", state: "created" }), review: { state: "failed", reasons: ["TTS_LOCAL_OOM"], job_id: job.id, job_kind: "tts", job_state: "failed" } })} />, createMockApi());
    expect(screen.getByRole("button", { name: `Problem: ${detail}` })).toBeVisible();
  });
  it("waits for the matching job revision before showing a resource failure detail", () => {
    const staleDetail = "Local voice paused: system swap is nearly full.";
    const detail = "Local voice paused: only 2.7 GiB of system memory is available; at least 4 GiB is required for this step.";
    const job = fx.job({ kind: "tts", state: "failed", revision: 2, error_code: "TTS_LOCAL_OOM", error_detail: staleDetail });
    useSyncStore.getState().applyJobSnapshot(job);
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ setup_status: "failed", review: { state: "failed", reasons: ["TTS_LOCAL_OOM"], job_id: job.id, job_kind: "tts", job_state: "failed", job_revision: 3 } })} />, createMockApi());
    expect(screen.queryByText(staleDetail)).toBeNull();
    expect(screen.getByRole("button", { name: /Problem: Local voice paused because/ })).toBeVisible();
    act(() => useSyncStore.getState().applyJobSnapshot({ ...job, revision: 3, error_detail: detail }));
    expect(screen.getByRole("button", { name: `Problem: ${detail}` })).toBeVisible();
  });
  it("opens a source from its thumbnail or title without displaying raw URLs", async () => {
    const summary = fx.sourceSummary({ source: { title: "My clip", platform: "douyin", duration_ms: 125000 }, thumbnail_artifact_id: "a1", active_extraction_status: "complete" });
    renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
    const card = screen.getByRole("article");
    expect(within(card).getByRole("img", { name: "Douyin" })).toBeVisible();
    expect(within(card).getByText("2:05")).toBeVisible();
    expect(within(card).getByRole("link", { name: "My clip" })).toHaveAttribute("href", "/projects/p1/sources/s1/setup");
    expect(within(card).getByRole("link", { name: "Open My clip" })).toHaveAttribute("href", "/projects/p1/sources/s1/setup");
    expect(card.textContent).not.toContain(summary.source.source_ref);
    await waitFor(() => expect(card.querySelector("img")).toHaveAttribute("src", "asset://thumb-a1"));
  });
  it("falls back to a placeholder when media access fails", async () => {
    const native = createFakeNative({ requestMediaUrl: () => Promise.reject(new Error("denied")) });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ thumbnail_artifact_id: "a1" })} />, createMockApi(), native);
    await waitFor(() => expect(screen.getByTestId("thumb-placeholder")).toBeVisible());
    expect(screen.getByTestId("thumb-placeholder").closest("a")!.querySelector("img")).toBeNull();
  });
  it("shows a repaired thumbnail after the previous artifact failed to load", async () => {
    const summary = fx.sourceSummary({ thumbnail_artifact_id: "old" });
    const view = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
    const thumbnail = () => screen.getByRole("article").querySelector('img[src^="asset://"]');
    await waitFor(() => expect(thumbnail()).toHaveAttribute("src", "asset://thumb-old"));
    fireEvent.error(thumbnail()!);
    expect(screen.getByTestId("thumb-placeholder")).toBeVisible();
    view.rerender(<SourceCard projectId="p1" summary={{ ...summary, thumbnail_artifact_id: "repaired" }} />);
    await waitFor(() => expect(thumbnail()).toHaveAttribute("src", "asset://thumb-repaired"));
  });
  it("shows indeterminate queued progress and updates to real transfer progress", async () => {
    const job = fx.job({ id: "j1", revision: 2, kind: "download", state: "queued", step: "queued" });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ current_job: job, review: { state: "processing" } })} />, createMockApi());
    const queued = screen.getByRole("progressbar");
    expect(queued).not.toHaveAttribute("aria-valuenow");
    expect(queued).toHaveAccessibleName(/Queued/);
    act(() => useSyncStore.getState().applyJobSnapshot({ ...job, state: "running", step: "Downloading · 1 MiB / 4 MiB · 512 KiB/s", revision: 3 }));
    expect(screen.getByRole("progressbar")).toHaveAccessibleName(/Downloading · 1 MiB/);
    expect(screen.queryByText(/Downloading · 1 MiB/)).toBeNull();
    expect(screen.getByText("1 MiB / 4 MiB · 512 KiB/s", { exact: false })).toBeVisible();
  });
  it("translates the running job step for Vietnamese users", () => {
    const job = fx.job({ id: "j1", revision: 2, kind: "download", state: "running", step: "Downloading video" });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ current_job: job, review: { state: "processing" } })} />, createMockApi(), undefined, { locale: "vi" });
    expect(screen.getByRole("progressbar")).toHaveAccessibleName(new RegExp(translateIn("vi", "steps.downloadingVideo")));
    expect(screen.queryByText("Downloading video", { exact: false })).toBeNull();
  });
  it("shows no stale percentage while initializing for Vietnamese users either", () => {
    const job = fx.job({ id: "j1", kind: "tts", state: "running", step: "Generating voice · 2 / 5 chunks", revision: 2 });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ current_job: job, review: { state: "processing" } })} />, createMockApi(), undefined, { locale: "vi" });
    // The engine keeps the last measured progress while a step re-initializes.
    act(() => useSyncStore.getState().applyJobEvent(fx.event({ job_id: job.id, job_revision: 3, project_id: "p1", batch_id: null, state: "running", step: "Initializing · Waiting for system resources", progress: 0.4 })));
    const bar = screen.getByRole("progressbar");
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).toHaveAccessibleName(new RegExp(translateIn("vi", "steps.initializing")));
    expect(screen.queryByText(/40%/)).toBeNull();
  });
  it("shows initialization without a stale percentage and resumes measured progress", () => {
    const job = fx.job({ id: "j1", kind: "tts", state: "running", step: "Initializing · Waiting for system resources", revision: 2 });
    renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ current_job: job, review: { state: "processing" } })} />, createMockApi());
    expect(screen.getByRole("progressbar")).not.toHaveAttribute("aria-valuenow");
    expect(screen.getByText(job.step!, { exact: false })).toBeVisible();
    expect(screen.queryByText(/40%/)).toBeNull();
    act(() => useSyncStore.getState().applyJobEvent(fx.event({ job_id: job.id, job_revision: 3, project_id: "p1", batch_id: null, state: "running", step: "Generating voice · 2 / 5 chunks", progress: 0.4 })));
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
  });
  it("draws progress around the running stage's icon and tells it in the tooltip", async () => {
    const job = fx.job({ id: "j1", kind: "tts", state: "running", step: "Generating voice", revision: 2 });
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={fx.sourceSummary({ setup_status: "processing", phase: "voicing", active_extraction_status: "complete", current_job: job, review: { state: "processing", job_kind: "tts", job_state: "running", job_revision: 2 } })} />, createMockApi());
    act(() => useSyncStore.getState().applyJobEvent(fx.event({ job_id: job.id, job_revision: 3, project_id: "p1", batch_id: null, state: "running", step: "Generating voice · 12 / 45 chunks", progress: 0.27 })));
    const ring = screen.getByRole("progressbar");
    const stage = ring.closest<HTMLElement>('[data-slot="stage"]')!;
    const icon = within(stage).getByRole("button", { name: /Voice/ });
    await user.hover(icon.parentElement!);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(/12 \/ 45 chunks · 27%/);
    expect(screen.getByText("Creating voice")).toBeVisible();
  });

});
