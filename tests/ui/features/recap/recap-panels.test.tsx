import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LocaleProvider } from "@/i18n";
import { createRecapStore } from "@/features/recap/recap-store";
import { ImportPanel } from "@/features/recap/ImportPanel";
import { ScriptPanel } from "@/features/recap/ScriptPanel";
import { UnderstandingPanel } from "@/features/recap/UnderstandingPanel";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";

describe("recap panels", () => {
  it("shows independent import rows and keeps narration behind script approval", () => {
    const store = createRecapStore("p1", "r1");
    store.setState({ items: [
      { id: "i1", recap_project_id: "r1", ordinal: 1, status: "failed", revision: 1, error_message: "bad url" },
      { id: "i2", recap_project_id: "r1", ordinal: 2, status: "queued", revision: 1 },
    ] });
    render(<LocaleProvider initialLocale="en"><ImportPanel store={store} /></LocaleProvider>);
    expect(screen.getByText("bad url")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Understand" })).toHaveLength(2);
  });
  it("requires a script before the script panel can approve", () => {
    const store = createRecapStore("p1", "r1");
    store.setState({ items: [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "queued", revision: 1 }], selectedItemId: "i1" });
    render(<LocaleProvider initialLocale="en"><ScriptPanel store={store} /></LocaleProvider>);
    expect(screen.getByRole("button", { name: "Generate script" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve script" })).not.toBeInTheDocument();
  });
});

it("renders the server cue array as readable transcript text", async () => {
  const api = createMockApi()
    .on("GET", "/projects/p1/recap/r1/items/i1/transcript", [{ start_ms: 120, end_ms: 800, text: "Xin chào" }])
    .on("GET", "/projects/p1/recap/r1/items/i1/scenes", [{ scene_id: "s1" }]);
  const store = createRecapStore("p1", "r1");
  store.setState({ items: [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "needs_review", revision: 1 }], selectedItemId: "i1" });
  const { user } = renderWithApi(<UnderstandingPanel store={store} />, api);
  await user.click(screen.getByRole("button", { name: "Load understanding" }));
  expect(await screen.findByDisplayValue(/Xin chào/)).toHaveValue("[120-800] Xin chào");
});
