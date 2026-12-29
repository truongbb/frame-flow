import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "@/i18n";
import { createRecapStore } from "@/features/recap/recap-store";
import { ImportPanel } from "@/features/recap/ImportPanel";
import { ScriptPanel } from "@/features/recap/ScriptPanel";
import { UnderstandingPanel } from "@/features/recap/UnderstandingPanel";
import { VoiceMixPanel } from "@/features/recap/VoiceMixPanel";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";

describe("recap panels", () => {
  it("rejects browser files when no real filesystem path is available", async () => {
    const api = createMockApi();
    const store = createRecapStore("p1", "r1");
    store.setState({ load: vi.fn().mockResolvedValue(undefined) });
    const { user } = renderWithApi(<ImportPanel store={store} />, api);
    await user.click(screen.getByRole("checkbox"));
    await user.upload(screen.getByLabelText("Video file"), [new File(["a"], "a.mp4", { type: "video/mp4" }), new File(["b"], "b.mp4", { type: "video/mp4" })]);
    expect(await screen.findByRole("alert")).toHaveTextContent("Selecting local files from a browser is not supported");
    expect(api.calls.filter((call) => call.method === "POST")).toHaveLength(0);
  });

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

it("hydrates the selected narration voice", async () => {
  const api = createMockApi().on("GET", "/projects/p1/recap/voices", [{ voice_id: "vi-female-1", label: "Linh", provider_id: "local", local: true, available: true }]);
  const store = createRecapStore("p1", "r1");
  store.setState({
    items: [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "narrated", revision: 1 }],
    selectedItemId: "i1",
    scripts: { i1: { id: "s1", recap_item_id: "i1", version: 1, language: "vi", style: "third_person", text: "Nội dung", scene_segments: [], status: "approved" } },
    itemState: { i1: { progress: 100, error: null, job: null, narration: { id: "n1", recap_item_id: "i1", script_id: "s1", voice_id: "vi-female-1", status: "ready" } } },
  });
  renderWithApi(<VoiceMixPanel store={store} />, api);
  await waitFor(() => expect(screen.getByRole("combobox")).toHaveValue("vi-female-1"));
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
