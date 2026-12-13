import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";

beforeEach(() => {
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  useSyncStore.getState().reset();
});
const FIRST = "/projects/p1/sources?limit=50";
function apiWith(
  items: ReturnType<typeof fx.sourceSummary>[],
  next: string | null = null,
): MockApi {
  return createMockApi()
    .on("GET", "/projects/p1", fx.project())
    .on("GET", FIRST, { items, next_cursor: next })
    .on(
      "GET",
      "/batches/b1",
      fx.batchView({
        batch: {
          status: "running",
          input_count: 3,
          completed_count: 1,
          failed_count: 1,
        },
      }),
    );
}

describe("library", () => {
  it("renders a source card with thumbnail, platform, duration, extraction and output status", async () => {
    const summary = fx.sourceSummary({
      source: { platform: "douyin", duration_ms: 125_000 },
      active_extraction_status: "complete",
      latest_render: {
        job_id: "r1",
        state: "completed",
        revision: 3,
        snapshot_id: "x",
      },
      thumbnail_artifact_id: "a1",
    });
    renderApp({ route: "/projects/p1", api: apiWith([summary]) });
    const card = await screen.findByRole("article");
    expect(within(card).getByText("Douyin")).toBeVisible();
    expect(within(card).getByText("2:05")).toBeVisible();
    expect(within(card).getByText("Extraction: complete")).toBeVisible();
    expect(within(card).getByText("Output: Rendered")).toBeVisible();
    await waitFor(() =>
      expect(card.querySelector("img")).toHaveAttribute(
        "src",
        "asset://thumb-a1",
      ),
    );
    expect(
      within(card).getByRole("button", { name: "Open output folder" }),
    ).toBeVisible();
  });
  it("falls back to a placeholder when media access fails", async () => {
    const native = createFakeNative({
      requestMediaUrl: () => Promise.reject(new Error("denied")),
    });
    renderApp({
      route: "/projects/p1",
      api: apiWith([fx.sourceSummary({ thumbnail_artifact_id: "a1" })]),
      native,
    });
    const card = await screen.findByRole("article");
    await waitFor(() =>
      expect(within(card).getByTestId("thumb-placeholder")).toBeVisible(),
    );
    expect(card.querySelector("img")).toBeNull();
  });
  it("shows live progress from job events over the summary job", async () => {
    const summary = fx.sourceSummary({
      current_job: fx.job({
        id: "j1",
        revision: 2,
        state: "running",
        kind: "download",
        step: "downloading",
      }),
    });
    const { events } = renderApp({
      route: "/projects/p1",
      api: apiWith([summary]),
    });
    await screen.findByRole("article");
    await waitFor(() =>
      expect(useSyncStore.getState().jobs.j1?.revision).toBe(2),
    );
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    act(() =>
      events.sockets[0].emit({
        job_id: "j1",
        job_revision: 3,
        state: "running",
        step: "downloading",
        progress: 0.4,
      }),
    );
    expect(await screen.findByRole("progressbar")).toHaveAttribute(
      "value",
      "0.4",
    );
  });
  it("lists batches derived from sources and links to batch review", async () => {
    renderApp({
      route: "/projects/p1",
      api: apiWith([
        fx.sourceSummary(),
        fx.sourceSummary({ source: { id: "s2", batch_id: "b1" } }),
        fx.sourceSummary({ source: { id: "s3", batch_id: null } }),
      ]),
    });
    const section = await screen.findByRole("region", { name: "Batches" });
    const links = within(section).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "/projects/p1/batches/b1");
    expect(await within(section).findByText("2 of 3 done")).toBeVisible();
  });
  it("loads the next page with the cursor", async () => {
    const api = apiWith([fx.sourceSummary()], "c2").on(
      "GET",
      "/projects/p1/sources?cursor=c2&limit=50",
      {
        items: [fx.sourceSummary({ source: { id: "s2", title: "Second" } })],
        next_cursor: null,
      },
    );
    const { user } = renderApp({ route: "/projects/p1", api });
    await user.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findAllByRole("article")).toHaveLength(2);
    expect(
      api.calls.some(
        (c) =>
          c.path === "/projects/p1/sources?cursor=c2&limit=50" &&
          c.projectId === "p1",
      ),
    ).toBe(true);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });
  it("reloads sources after a terminal event for a visible source job", async () => {
    const summary = fx.sourceSummary({
      current_job: fx.job({ id: "j1", revision: 2, state: "running" }),
    });
    const api = apiWith([summary]).on(
      "GET",
      "/jobs/j1",
      fx.jobView({ revision: 3, state: "completed" }),
    );
    const { events } = renderApp({ route: "/projects/p1", api });
    await screen.findByRole("article");
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    await act(async () => {
      await Promise.resolve();
    });
    vi.useFakeTimers();
    try {
      const before = api.calls.filter((c) => c.path === FIRST).length;
      act(() =>
        events.sockets[0].emit({
          job_id: "j1",
          job_revision: 3,
          state: "completed",
        }),
      );
      await act(async () => {
        await vi.advanceTimersByTimeAsync(499);
      });
      expect(api.calls.filter((c) => c.path === FIRST)).toHaveLength(before);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(api.calls.filter((c) => c.path === FIRST)).toHaveLength(
        before + 1,
      );
    } finally {
      vi.useRealTimers();
    }
  });
  it("links Open in editor to the editor route", async () => {
    const { user, location } = renderApp({
      route: "/projects/p1",
      api: apiWith([fx.sourceSummary({ source: { id: "s2" } })]),
    });
    await user.click(
      await screen.findByRole("link", { name: "Open in editor" }),
    );
    await waitFor(() =>
      expect(location()).toBe("/projects/p1/sources/s2/editor"),
    );
    await waitFor(() =>
      expect(screen.queryByText("Editor is not available yet")).toBeNull(),
    );
  });
});
