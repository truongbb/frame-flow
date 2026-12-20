import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { draftFromState, patchSegment, serializeDraft } from "@/features/editor/model";
import { draftStorageKey } from "@/features/editor/project-persistence";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { EditorSaveRequest } from "@/lib/api/types";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "./fixtures";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => { useSyncStore.getState().reset(); localStorage.clear(); });

const AI_BOX = { x: 0.05, y: 0.8, width: 0.9, height: 0.15 };

/** A dirty draft stashed before an AI run that changed only the layout (same editor revision). */
function setup() {
  const before = fixtureEditorState();
  const stashed = patchSegment(draftFromState(before), "a", { translated_text: "MỘT (của tôi)" });
  localStorage.setItem(draftStorageKey("src-1"), serializeDraft(stashed));
  const server = fixtureEditorState({ render_spec: { ...structuredClone(before.render_spec), subtitle_box: AI_BOX } });
  expect(server.editor_revision).toBe(before.editor_revision);
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", server)
    .on("GET", "/sources/src-1/preview", fixturePreview(server))
    .on("PUT", "/sources/src-1/editor", { state: server, id_map: {} });
  const view = renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  return { ...view, api, before };
}
const savedBody = (api: ReturnType<typeof setup>["api"]) =>
  api.calls.find((c) => c.method === "PUT" && c.path === "/sources/src-1/editor")?.body as EditorSaveRequest | undefined;

it("a restored stash flags the AI layout change and Save cannot overwrite it silently", async () => {
  const { user, api } = setup();
  const dialog = await screen.findByRole("dialog", { name: "Layout changed" });
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
  // Taking the server layout keeps the user's cue edit.
  await user.click(within(dialog).getByRole("button", { name: "Dùng bố cục mới" }));
  expect(screen.queryByRole("dialog", { name: "Layout changed" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(savedBody(api)).toBeDefined());
  const body = savedBody(api)!;
  expect(body.render_spec?.subtitle_box).toEqual(AI_BOX);
  expect(JSON.stringify(body)).toContain("MỘT (của tôi)");
});

it("keeping my layout is an explicit choice that then saves the draft layout", async () => {
  const { user, api, before } = setup();
  const dialog = await screen.findByRole("dialog", { name: "Layout changed" });
  await user.click(within(dialog).getByRole("button", { name: "Giữ bố cục của tôi" }));
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(savedBody(api)).toBeDefined());
  expect(savedBody(api)!.render_spec?.subtitle_box ?? null).toEqual(before.render_spec.subtitle_box ?? null);
});
