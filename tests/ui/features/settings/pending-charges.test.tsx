import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { fx } from "../../support/fixtures";
import { useProjectStore } from "@/features/projects/project-store";
import { resetStores, settingsApi } from "./settings-support";

beforeEach(resetStores);
const ROUTE = "/settings?section=providers";
const SECTION = "Requests with unknown outcome";

describe("pending provider charges", () => {
  it("lists outcome-unknown sources of the open project and retries with acknowledgement", async () => {
    useProjectStore.setState({ current: fx.project(), status: "ready", error: null });
    const unknown = fx.sourceSummary({
      source: { id: "s2", source_ref: "https://www.douyin.com/video/7" },
      review: { state: "needs_attention", reasons: ["PROVIDER_OUTCOME_UNKNOWN"], job_id: "jt", job_kind: "translate", job_state: "waiting_review", job_revision: 4 },
    });
    const other = fx.sourceSummary({ review: { state: "needs_attention", reasons: ["TTS_OVERFLOW"], job_id: "jx", job_kind: "tts", job_state: "waiting_review" } });
    const api = settingsApi()
      .on("GET", "/projects/p1/sources?limit=200", { items: [other], next_cursor: "c2" })
      .on("GET", "/projects/p1/sources?cursor=c2&limit=200", { items: [unknown], next_cursor: null })
      .on("POST", "/jobs/jt/retry", fx.jobView({ id: "jt", kind: "translate", state: "queued", revision: 5 }));
    const { user } = renderApp({ route: ROUTE, api });
    const section = await screen.findByRole("region", { name: SECTION });
    const row = await within(section).findByRole("group", { name: "https://www.douyin.com/video/7" });
    expect(row).toHaveTextContent("Translation");
    expect(within(section).queryByText("https://www.bilibili.com/video/BV1x")).toBeNull();
    expect(api.calls.filter((c) => c.path.startsWith("/projects/p1/sources")).every((c) => c.projectId === "p1")).toBe(true);
    await user.click(within(row).getByRole("button", { name: "Retry failed step" }));
    const dialog = screen.getByRole("dialog", { name: "Retry may charge again" });
    await user.click(within(dialog).getByLabelText("I understand this request may be charged again"));
    await user.click(within(dialog).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.calls.find((c) => c.path === "/jobs/jt/retry")).toMatchObject({ body: { acknowledge_possible_charge: true }, projectId: "p1" }));
  });

  it("asks to open a project when none is open", async () => {
    const api = settingsApi();
    renderApp({ route: ROUTE, api });
    const section = await screen.findByRole("region", { name: SECTION });
    expect(within(section).getByText("Open a project to review its pending provider requests.")).toBeVisible();
    expect(api.calls.some((c) => c.path.includes("/sources"))).toBe(false);
  });

  it("is not shown when every provider is local", async () => {
    const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "ollama", capabilities: { local: true, requires_key: false } })] });
    renderApp({ route: ROUTE, api });
    expect(await screen.findByRole("group", { name: "Provider ollama" })).toBeVisible();
    expect(screen.queryByRole("region", { name: SECTION })).toBeNull();
  });

  it("still shows an unresolved request after its paid provider was removed", async () => {
    useProjectStore.setState({ current: fx.project(), status: "ready", error: null });
    const unknown = fx.sourceSummary({
      source: { id: "s2", source_ref: "https://www.douyin.com/video/7" },
      review: { state: "needs_attention", reasons: ["PROVIDER_OUTCOME_UNKNOWN"], job_id: "jt", job_kind: "translate", job_state: "waiting_review", job_revision: 4 },
    });
    const api = settingsApi()
      .on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "ollama", capabilities: { local: true, requires_key: false } })] })
      .on("GET", "/projects/p1/sources?limit=200", { items: [unknown], next_cursor: null });
    renderApp({ route: ROUTE, api });
    const section = await screen.findByRole("region", { name: SECTION });
    expect(await within(section).findByRole("button", { name: "Retry failed step" })).toBeEnabled();
  });

  it("stays away with local providers when the project has no such request", async () => {
    useProjectStore.setState({ current: fx.project(), status: "ready", error: null });
    const api = settingsApi()
      .on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "ollama", capabilities: { local: true, requires_key: false } })] })
      .on("GET", "/projects/p1/sources?limit=200", { items: [fx.sourceSummary()], next_cursor: null });
    renderApp({ route: ROUTE, api });
    expect(await screen.findByRole("group", { name: "Provider ollama" })).toBeVisible();
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/sources?limit=200")).toBe(true));
    expect(screen.queryByRole("region", { name: SECTION })).toBeNull();
  });

  it("checks exactly the first 500 sources and reports truncation", async () => {
    useProjectStore.setState({ current: fx.project(), status: "ready", error: null });
    const page = (count: number) => ({ items: Array.from({ length: count }, (_, i) => fx.sourceSummary({ source: { id: `s${i}`, source_ref: `ref-${i}` } })), next_cursor: "next" });
    const api = settingsApi()
      .on("GET", "/projects/p1/sources?limit=200", page(200))
      .on("GET", "/projects/p1/sources?cursor=next&limit=200", page(200))
      .on("GET", "/projects/p1/sources?cursor=next&limit=100", { items: Array.from({ length: 100 }, (_, i) => fx.sourceSummary({ source: { id: `s${400 + i}`, source_ref: `ref-${400 + i}` } })), next_cursor: "more" });
    renderApp({ route: ROUTE, api });
    const section = await screen.findByRole("region", { name: SECTION });
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/sources?cursor=next&limit=100")).toBe(true));
    const scans = api.calls.filter((c) => c.path.startsWith("/projects/p1/sources")).map((c) => c.path);
    expect(scans).toContain("/projects/p1/sources?limit=200");
    expect(scans).toContain("/projects/p1/sources?cursor=next&limit=200");
    expect(scans).toContain("/projects/p1/sources?cursor=next&limit=100");
    expect(within(section).getByText("Only the first 500 videos of this project were checked.")).toBeVisible();
  });
});
