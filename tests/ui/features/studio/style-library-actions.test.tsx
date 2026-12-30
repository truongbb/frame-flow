import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { BridgeProvider } from "@/app/providers";
import { setActiveLocale } from "@/i18n/store";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { createStudioStore } from "@/features/studio/studio-store";
import { StudioProvider } from "@/features/studio/StudioContext";
import { StyleLibraryActions } from "@/features/studio/panels/StyleLibraryActions";
import type { MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

async function renderActions(api: MockApi, actions: Record<string, unknown>, locale: "en" | "vi" = "en") {
  setActiveLocale(locale);
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  studio.setState(actions as never);   // F1's store actions, mocked
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "text" as const, setPanel: () => undefined };
  render(<BridgeProvider native={createFakeNative()}><MemoryRouter><StudioProvider value={value}><StyleLibraryActions /></StudioProvider></MemoryRouter></BridgeProvider>);
  return userEvent.setup();
}

describe("StyleLibraryActions", () => {
  const api = () => studioApi().on("GET", "/subtitle-style-library", [{ id: "sl1", name: "Kiểu A" }]);

  it("applies a library style and shows no notice when nothing was kept", async () => {
    const applyLibraryStyle = vi.fn().mockResolvedValue({ kept: 0 });
    const user = await renderActions(api(), { applyLibraryStyle });
    await user.click(screen.getByRole("button", { name: "Apply style from library" }));
    await user.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Choose Kiểu A" }));
    await waitFor(() => expect(applyLibraryStyle).toHaveBeenCalledWith("sl1", { overwriteAll: false }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("tells how many edits were kept and overwrites them on request", async () => {
    const applyLibraryStyle = vi.fn().mockResolvedValueOnce({ kept: 3 }).mockResolvedValueOnce({ kept: 0 });
    const user = await renderActions(api(), { applyLibraryStyle });
    await user.click(screen.getByRole("button", { name: "Apply style from library" }));
    await user.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Choose Kiểu A" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Kept 3 of your edits");
    await user.click(screen.getByRole("button", { name: "Overwrite all" }));
    await waitFor(() => expect(applyLibraryStyle).toHaveBeenLastCalledWith("sl1", { overwriteAll: true }));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });

  it("uses the Vietnamese strings", async () => {
    const user = await renderActions(api(), { applyLibraryStyle: vi.fn().mockResolvedValue({ kept: 2 }) }, "vi");
    await user.click(screen.getByRole("button", { name: "Áp dụng kiểu từ thư viện" }));
    await user.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Chọn Kiểu A" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Đã giữ 2 chỉnh sửa của bạn");
    expect(screen.getByRole("button", { name: "Ghi đè tất cả" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu kiểu này vào thư viện" })).toBeInTheDocument();
  });

  it("saves the style under a trimmed name", async () => {
    const saveStyleToLibrary = vi.fn().mockResolvedValue(undefined);
    const user = await renderActions(api(), { saveStyleToLibrary });
    await user.click(screen.getByRole("button", { name: "Save this style to the library" }));
    const dialog = within(await screen.findByRole("dialog"));
    await user.type(dialog.getByRole("textbox", { name: "Name" }), " Kiểu B ");
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saveStyleToLibrary).toHaveBeenCalledWith("Kiểu B"));
  });
});
