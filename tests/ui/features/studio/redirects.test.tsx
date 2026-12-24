import { beforeEach, expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { useSyncStore } from "@/features/jobs/sync-store";
import { useProjectStore } from "@/features/projects/project-store";
import { SourceCard } from "@/features/sources/SourceCard";
import { useConnectionStore } from "@/lib/connection-store";
import { fx } from "../../support/fixtures";
import { createMockApi } from "../../support/mock-api";
import { renderApp } from "../../support/render-app";
import { renderWithApi } from "../../support/render-with-api";
import { studioApi } from "./support";

const resetStores = () => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); };
beforeEach(resetStores);

it.each([
  ["/projects/p1/sources/s1/setup", "/projects/p1/sources/s1?panel=regions"],
  ["/projects/p1/sources/s1/extraction", "/projects/p1/sources/s1?panel=subtitles"],
  ["/projects/p1/sources/s1/editor", "/projects/p1/sources/s1?panel=subtitles"],
  ["/projects/p1/sources/s1/editor?view=approve", "/projects/p1/sources/s1?panel=review"],
  ["/projects/p1/sources/s1/logs", "/projects/p1/sources/s1?panel=logs"],
])("redirects %s to %s", async (from, to) => {
  const { location } = renderApp({ route: from, api: studioApi() });
  await waitFor(() => expect(location()).toBe(to));
});

/** Where each link a source card renders must land. */
const CARD_LANDS: Record<string, string> = {
  "/projects/p1/sources/s1/setup": "/projects/p1/sources/s1?panel=regions",
  "/projects/p1/sources/s1/editor": "/projects/p1/sources/s1?panel=subtitles",
  "/projects/p1/sources/s1/extraction": "/projects/p1/sources/s1?panel=subtitles",
  "/projects/p1/sources/s1/editor?view=approve": "/projects/p1/sources/s1?panel=review",
};
it("old card links still land in the studio", async () => {
  const summary = fx.sourceSummary({
    effective_workflow_mode: "ai_auto", workflow_mode: "ai_auto", active_extraction_status: "complete", workflow_status: "awaiting_approval",
    ai_run: { id: "r1", mode: "ai_auto", state: "completed", step: "tool", detail: "", turn_count: 1, max_turns: 40 },
  });
  const card = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
  const hrefs = [...new Set(Array.from(card.container.querySelectorAll("a[href]"), (a) => a.getAttribute("href")!))]
    .filter((href) => href.startsWith("/projects/p1/sources/s1"));
  card.unmount();
  expect(hrefs).toEqual(expect.arrayContaining(["/projects/p1/sources/s1/setup", "/projects/p1/sources/s1/editor?view=approve"]));
  for (const href of hrefs) {
    expect(CARD_LANDS[href]).toBeDefined();                       // a new card link needs a row above
    resetStores();
    const app = renderApp({ route: href, api: studioApi() });
    await waitFor(() => expect(app.location()).toBe(CARD_LANDS[href]));
    expect(await screen.findByRole("toolbar", { name: "Studio panels" })).toBeInTheDocument();
    app.unmount();
  }
});
