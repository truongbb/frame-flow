import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, Link, Route, RouterProvider, Routes } from "react-router";
import type { StoreApi } from "zustand";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders, type NativeBridge } from "@/app/providers";
import { EngineGate, SidecarGate } from "@/app/SidecarGate";
import { projectChildRoutes } from "@/app/routes";
import { ProjectRoute } from "@/features/projects/ProjectRoute";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { StudioState } from "@/features/studio/studio-store";
import { useConnectionStore } from "@/lib/connection-store";
import type { EditorSaveRequest } from "@/lib/api/types";
import { createFakeEvents } from "../../support/fake-events";
import { createFakeNative } from "../../support/fake-native";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { fx } from "../../support/fixtures";
import type { MockApi } from "../../support/mock-api";
import { fixtureEditorState, fixturePreview } from "../editor/fixtures";
import { renderStudio, studioApi as baseApi, writes } from "./support";

// The studio keeps its store to itself. Record each one, so a test can set a draft without going through a panel's UI.
const created = vi.hoisted(() => ({ stores: [] as unknown[] }));
vi.mock("@/features/studio/studio-store", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/studio/studio-store")>();
  return {
    ...actual,
    createStudioStore: (...args: Parameters<typeof actual.createStudioStore>) => {
      const store = actual.createStudioStore(...args);
      created.stores.push(store);
      return store;
    },
  };
});
const studio = () => (created.stores.at(-1) as StoreApi<StudioState>).getState();

beforeEach(() => {
  created.stores.length = 0;
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

type User = ReturnType<typeof userEvent.setup>;
const SUBTITLES = "/projects/p1/sources/s1?panel=subtitles";
const TRANSCRIPT_REQUIRED = "Your other changes are saved. The reference clip is not: add what it says (its transcript), or choose Discard to drop it.";

/** studioApi with a video outside any batch, so the studio's own back link leads to the project. */
const studioApi = (o: Parameters<typeof baseApi>[0] = {}) =>
  baseApi({ ...o, detail: { ...o.detail, source: { batch_id: null, ...o.detail?.source } } });
/** The studio's back link. The shell has one of its own, hidden by CSS that jsdom does not apply. */
const backLink = () => screen.getAllByRole("link", { name: "Back to project" })[0];
const leave = async (user: User) => { await user.click(backLink()); return within(await screen.findByRole("alertdialog")); };
const choose = async (user: User, name: string) => user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name }));

async function makeDirty(value = "Bản nháp") {
  fireEvent.change(await screen.findByLabelText("Translated text"), { target: { value } });
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
}
/** A picked reference clip without its transcript, set through the store. */
async function pickReferenceClip() {
  await screen.findByRole("button", { name: "Audio & voice" });
  act(() => studio().setReference({ file: new File(["voice"], "voice.wav", { type: "audio/wav" }), transcript: "" }));
  expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();
}
const puts = (api: MockApi, path: string) => api.calls.filter((c) => c.method === "PUT" && c.path === path);
const editorPut = (api: MockApi) => puts(api, "/sources/s1/editor");
const saves = (api: MockApi) => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  return api.on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
};
/** A native bridge whose window close the test triggers itself. */
function closableNative() {
  let handler!: (e: { preventDefault(): void }) => void | Promise<void>;
  const native: NativeBridge = createFakeNative({
    onCloseRequested: (h) => { handler = h; return Promise.resolve(() => undefined); }, destroyWindow: vi.fn(() => Promise.resolve()),
  });
  return { native, close: async () => { const preventDefault = vi.fn(); await act(async () => { await handler({ preventDefault }); }); return preventDefault; } };
}
/** The project routes with a link to another video beside them. */
function renderWithSwitchLink({ api, initial }: { api: MockApi; initial: string }) {
  const events = createFakeEvents({ autoAuthenticate: true });
  const router = createMemoryRouter([{ path: "*", element: (
    <EngineGate><Routes><Route path="/projects/:projectId/*" element={(
      <ProjectRoute><Link to="/projects/p1/sources/s2?panel=ai">Switch source</Link><Routes>{projectChildRoutes()}</Routes></ProjectRoute>
    )} /></Routes></EngineGate>
  ) }], { initialEntries: [initial] });
  render(
    <AppProviders sidecar={createFakeSidecar({ state: "ready", port: 5000 })} createApi={() => api} native={createFakeNative()} connectEvents={events.connect} locale="en">
      <SidecarGate><RouterProvider router={router} /></SidecarGate>
    </AppProviders>,
  );
  return { user: userEvent.setup(), router };
}

describe("leaving the studio", () => {
  it("asks before leaving with a dirty draft; Stay keeps the studio", async () => {
    const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
    await makeDirty();
    const dialog = await leave(user);
    await user.click(dialog.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(location()).toBe(SUBTITLES);
    expect(screen.getByLabelText("Translated text")).toHaveValue("Bản nháp");
  });
  it("Save and leave runs the save sequence then navigates", async () => {
    const api = saves(studioApi({ preview: "playable" }));
    const { user, location } = renderStudio({ api, panel: "subtitles" });
    await makeDirty();
    await leave(user);
    await choose(user, "Save and leave");
    await waitFor(() => expect(location()).toBe("/projects/p1"));
    expect(editorPut(api)).toHaveLength(1);
  });
  it("Discard drops the drafts, clears the stash for this source and navigates", async () => {
    const api = studioApi();
    const { user, location } = renderStudio({ api, panel: "subtitles" });
    await makeDirty();
    await waitFor(() => expect(localStorage.getItem("frameflow.editor.draft.s1")).not.toBeNull());
    await leave(user);
    await choose(user, "Discard");
    await waitFor(() => expect(location()).toBe("/projects/p1"));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });            // the stores are disposed a tick later
    expect(localStorage.getItem("frameflow.editor.draft.s1")).toBeNull();
    expect(writes(api)).toEqual([]);
  });
  it("a clean studio navigates without asking", async () => {
    const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
    await screen.findByLabelText("Translated text");
    await user.click(backLink());
    await waitFor(() => expect(location()).toBe("/projects/p1"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("switching panels never asks", async () => {
    const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
    await makeDirty();
    (document.activeElement as HTMLElement | null)?.blur();
    for (const key of ["2", "4", "5", "6", "1"]) await user.keyboard(key);
    await user.click(screen.getByRole("button", { name: "Audio & voice" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
  });
  it("a typed AI note alone still asks before leaving", async () => {
    const { user } = renderStudio({ api: studioApi({ detail: { workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } }), panel: "ai" });
    await user.type(await screen.findByLabelText(/note/i), "giữ tên riêng");
    await user.click(backLink());
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
  });
});

describe("a save that cannot finish keeps the user in the studio", () => {
  it("a failed Save and leave stays and records the failed part", async () => {
    const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 409, code: "REVISION_CONFLICT" });
    const { user, location } = renderStudio({ api, panel: "subtitles" });
    await makeDirty();
    await leave(user);
    await choose(user, "Save and leave");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(location()).toBe(SUBTITLES);
    expect(studio().saveFailure?.part).toBe("editor");
    expect(screen.getByText(/^Save stopped at subtitles and layout/)).toBeInTheDocument();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  });
  it("Save and leave does not write over an unresolved conflict", async () => {
    const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 409, code: "REVISION_CONFLICT" });
    const { user, location } = renderStudio({ api, panel: "subtitles" });
    await makeDirty();
    await leave(user);
    await choose(user, "Save and leave");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    const dialog = await leave(user);
    await choose(user, "Save and leave");
    expect(await dialog.findByRole("alert")).toHaveTextContent("The video changed elsewhere. Reload it before saving again.");
    expect(editorPut(api)).toHaveLength(1);
    expect(location()).toBe(SUBTITLES);
  });
  it("Save and leave while a mode change is being written says so and stays", async () => {
    const api = studioApi({ preview: "playable" });
    const { user, location } = renderStudio({ api, panel: "ai" });
    await screen.findByRole("button", { name: "Audio & voice" });
    act(() => studio().setNote("giữ tên riêng"));
    const mode = api.defer("PUT", "/sources/s1/workflow");
    act(() => { void studio().changeMode("ai_review"); });
    await waitFor(() => expect(studio().busy).toBe(true));
    const dialog = await leave(user);
    await choose(user, "Save and leave");
    const alert = await dialog.findByRole("alert");
    expect(alert).toHaveTextContent("The project is busy. Try again when the current job finishes.");
    expect(alert).not.toHaveTextContent("undefined");
    expect(location()).toBe("/projects/p1/sources/s1?panel=ai");
    await act(async () => { mode.reject(new Error("stop")); });
  });
  it("Save and leave stays when the save had to skip an invalid extraction form", async () => {
    const api = studioApi();
    const { user, location } = renderStudio({ api, panel: "subtitles" });
    await screen.findByLabelText("Translated text");
    act(() => studio().setExtraction("sample_fps", 99));
    const dialog = await leave(user);
    await choose(user, "Save and leave");
    expect(await dialog.findByRole("alert")).toHaveTextContent("Draw the subtitle region");        // the first problem, as on Save
    expect(location()).toBe(SUBTITLES);
    expect(studio().extraction.form?.sample_fps).toBe(99);
    expect(puts(api, "/sources/s1/extraction")).toEqual([]);
  });
});

describe("a reference clip without its transcript", () => {
  it("Save and leave keeps the dialog open and the clip pending", async () => {
    const api = studioApi({ preview: "playable" });
    const { user, location } = renderStudio({ api, panel: "audio" });
    await pickReferenceClip();
    const dialog = await leave(user);
    await user.click(dialog.getByRole("button", { name: "Save and leave" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(TRANSCRIPT_REQUIRED);
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
    expect(api.calls.some((c) => c.path === "/sources/s1/voice-reference")).toBe(false);
    await user.click(dialog.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();                       // the clip is still pending
    expect(studio().reference.file?.name).toBe("voice.wav");
    expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
  });
  it("shows the message in Vietnamese", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "audio", locale: "vi" });
    await waitFor(() => expect(created.stores.length).toBeGreaterThan(0));
    await waitFor(() => expect(studio().status).toBe("ready"));
    act(() => studio().setReference({ file: new File(["voice"], "voice.wav", { type: "audio/wav" }), transcript: "" }));
    await user.click(document.querySelector<HTMLElement>("a.breadcrumb-parent")!);
    const dialog = within(await screen.findByRole("alertdialog"));
    await user.click(dialog.getAllByRole("button").at(-1)!);
    expect(await dialog.findByRole("alert")).toHaveTextContent("Các thay đổi khác đã được lưu. Đoạn giọng mẫu thì chưa: hãy nhập lời thoại của nó, hoặc chọn Bỏ thay đổi để bỏ nó.");
  });
  it("Save and close keeps the window and the dialog; Discard and close then closes", async () => {
    const { native, close } = closableNative();
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "audio", native });
    await pickReferenceClip();
    expect(await close()).toHaveBeenCalledTimes(1);
    const dialog = within(await screen.findByRole("alertdialog"));
    await user.click(dialog.getByRole("button", { name: "Save and close" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(TRANSCRIPT_REQUIRED);
    expect(native.destroyWindow).not.toHaveBeenCalled();
    expect(dialog.getByRole("button", { name: "Discard and close" })).toBeEnabled();
    await user.click(dialog.getByRole("button", { name: "Discard and close" }));
    await waitFor(() => expect(native.destroyWindow).toHaveBeenCalledTimes(1));
  });
});

it("a window close while dirty is prevented and Discard and close closes the window", async () => {
  const { native, close } = closableNative();
  const { user } = renderStudio({ api: studioApi(), panel: "subtitles", native });
  await makeDirty();
  expect(await close()).toHaveBeenCalledTimes(1);
  await choose(user, "Discard and close");
  await waitFor(() => expect(native.destroyWindow).toHaveBeenCalledTimes(1));
});

// Ported from features/sources/workspace-navigation.test.tsx, which covered the five-tab workspace.
describe("workspace navigation", () => {
  it("asks before leaving for another video and starts the next video clean", async () => {
    const second = fixtureEditorState({ project_id: "p1", source_id: "s2" });
    const api = studioApi()
      .on("GET", "/sources/s2", fx.sourceDetail({ source: { id: "s2", title: "Second video" }, effective_workflow_mode: "ai_review", workflow_note: "saved note" }))
      .on("GET", "/sources/s2/editor", second)
      .on("GET", "/sources/s2/preview", fixturePreview(second))
      .on("GET", "/sources/s2/ai-runs", { runs: [] });
    const { user, router } = renderWithSwitchLink({ api, initial: SUBTITLES });
    await makeDirty("chỉ ở s1");
    await user.click(screen.getByRole("link", { name: "Switch source" }));
    await choose(user, "Discard");
    await waitFor(() => expect(router.state.location.pathname + router.state.location.search).toBe("/projects/p1/sources/s2?panel=ai"));
    expect(await screen.findByDisplayValue("saved note")).toBeInTheDocument();
    expect(screen.queryByText("Unsaved changes")).toBeNull();
    expect(localStorage.getItem("frameflow.editor.draft.s1")).toBeNull();
  });
  it.each([["subtitles", "Subtitles"], ["ai", "AI"]] as const)("marks only the open panel as current on ?panel=%s", async (panel, name) => {
    renderStudio({ api: studioApi({ detail: { effective_workflow_mode: "ai_auto" } }), panel });
    const rail = within(await screen.findByRole("toolbar", { name: "Studio panels" }));
    expect(rail.getAllByRole("button", { pressed: true })).toEqual([rail.getByRole("button", { name })]);
  });
  it("returns from a dirty studio to Projects even if draft storage is full", async () => {
    const { user, location } = renderStudio({ api: studioApi().on("GET", "/projects", [fx.project()]), panel: "subtitles" });
    await makeDirty();
    const original = Storage.prototype.setItem;
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (key.startsWith("frameflow.editor.draft")) throw new DOMException("Full", "QuotaExceededError");
      return original.call(this, key, value);
    });
    try {
      await user.click(within(screen.getByRole("navigation", { name: "Breadcrumb" })).getByRole("link", { name: "Workspace" }));
      await choose(user, "Discard");
      expect(await screen.findByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
      expect(location()).toBe("/");
      expect(screen.queryByLabelText("Translated text")).toBeNull();
    } finally { spy.mockRestore(); }
  });
});
