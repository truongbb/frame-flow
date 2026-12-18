import { act, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { BatchSources } from "@/features/sources/BatchSources";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); useSyncStore.getState().reset(); });
afterEach(() => { vi.useRealTimers(); });

it("refreshes the batch video cards when voice jobs change without websocket events", async () => {
  const path = "/projects/p1/sources?offset=0&limit=24&batch_id=b1";
  const active = fx.sourceSummary({
    setup_status: "processing",
    review: { state: "processing", job_id: "j1", job_kind: "tts", job_state: "running", job_revision: 2 },
    current_job: fx.job({ id: "j1", kind: "tts", state: "running", revision: 2, step: "Synthesizing test voice" }),
  });
  const api = createMockApi().on("GET", path, { items: [active], total: 1, next_cursor: null });
  const rendered = await act(async () => renderWithApi(<BatchSources projectId="p1" batchId="b1" />, api));
  expect(screen.getByRole("progressbar", { name: "Synthesizing test voice" })).toBeVisible();
  const paused = fx.sourceSummary({
    setup_status: "review",
    review: { state: "needs_attention", reasons: ["TTS_LOCAL_FAILED"], job_id: "j1", job_kind: "tts", job_state: "waiting_review", job_revision: 5 },
    current_job: fx.job({ id: "j1", kind: "tts", state: "waiting_review", revision: 5, error_code: "TTS_LOCAL_FAILED" }),
  });
  api.on("GET", path, { items: [paused], total: 1, next_cursor: null });
  await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
  expect(screen.queryByRole("progressbar", { name: "Synthesizing test voice" })).toBeNull();
  expect(screen.getByRole("button", { name: /Problem: Local voice synthesis failed/ })).toBeVisible();
  rendered.unmount();
  const calls = api.calls.length;
  await vi.advanceTimersByTimeAsync(30_000);
  expect(api.calls).toHaveLength(calls);
});
