import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AudioInspector } from "@/features/editor/AudioInspector";
import { OverlayInspector } from "@/features/editor/OverlayInspector";
import { createEditorStore } from "@/features/editor/store";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import { fixtureEditorState, fixturePreview } from "./fixtures";
import { createMockApi } from "../../support/mock-api";

function storeFor(overrides: Parameters<typeof fixtureEditorState>[0] = {}) {
  const state = fixtureEditorState(overrides);
  const persistence: EditorPersistence = {
    load: async () => state,
    loadPreview: async () => fixturePreview(state),
    save: vi.fn(),
    stash: vi.fn(),
    readStash: () => null,
    clearStash: vi.fn(),
    readUnsupportedStash: () => null,
    clearUnsupportedStash: vi.fn(),
  };
  const store = createEditorStore({ persistence, sourceId: state.source_id });
  return { store, persistence };
}

describe("overlay inspector", () => {
  it("adds a default mask, switches crop mode and edits mirror/speed", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    render(
      <OverlayInspector
        store={store}
        api={createMockApi()}
        projectId="proj-1"
        onModeChange={vi.fn()}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    expect(store.getState().history?.present.render_spec.masks).toHaveLength(1);
    await user.selectOptions(screen.getByLabelText("Crop preset"), "custom");
    expect(
      store.getState().history?.present.render_spec.transform.crop_preset,
    ).toBe("custom");
    await user.click(screen.getByRole("checkbox", { name: /Mirror/ }));
    expect(store.getState().history?.present.render_spec.transform.mirror).toBe(
      true,
    );
  });
  it("uploads an image watermark using the project asset endpoint", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    const api = createMockApi().on("POST", "/projects/proj-1/assets", {
      id: "wm-1",
      kind: "watermark",
    });
    render(
      <OverlayInspector
        store={store}
        api={api}
        projectId="proj-1"
        onModeChange={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Add image watermark");
    await user.upload(
      input,
      new File(["image"], "mark.png", { type: "image/png" }),
    );
    expect(
      api.calls.find((c) => c.path === "/projects/proj-1/assets")?.body,
    ).toBeInstanceOf(FormData);
    expect(
      store.getState().history?.present.render_spec.watermarks[0]
        .image_artifact_id,
    ).toBe("wm-1");
  });
});

describe("audio inspector", () => {
  it("disables separated modes without separation and keeps voice/original volumes independent", async () => {
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "missing",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    expect(
      screen.getByRole("option", { name: "Background only" }),
    ).toBeDisabled();
    fireEvent.change(screen.getByRole("slider", { name: "Original volume" }), {
      target: { value: "0.4" },
    });
    expect(
      store.getState().history?.present.render_spec.audio.original_volume,
    ).toBe(0.4);
    expect(
      store.getState().history?.present.render_spec.audio.voice_volume,
    ).toBe(1);
    store.getState().dispose();
  });
  it("reveals vocals volume only for background plus vocals when separation is ready", async () => {
    const user = userEvent.setup();
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "ready",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    await user.selectOptions(
      screen.getByLabelText("Music mode"),
      "background_plus_vocals",
    );
    expect(screen.getByRole("slider", { name: "Vocals volume" })).toBeVisible();
  });
});
