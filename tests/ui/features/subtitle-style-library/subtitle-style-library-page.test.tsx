import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { SubtitleStyleLibraryItem } from "@/features/subtitle-style-library/api";
import { DEFAULT_STYLE } from "@/features/subtitle-style-library/style-form";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";

beforeEach(() => {
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:font-1"), revokeObjectURL: vi.fn() }));
});

function item(over: Partial<SubtitleStyleLibraryItem> = {}): SubtitleStyleLibraryItem {
  return {
    id: "s1", name: "Phụ đề vàng", style: { ...DEFAULT_STYLE, primary_color: "#FFD400FF", font_size_px: 56 }, font_sha256: null, revision: 4,
    created_by_preset_id: null, used_by: [], created_at: "2026-12-25T00:00:00Z", updated_at: "2026-12-25T00:00:00Z", ...over,
  };
}

const dataOf = (body: unknown) => JSON.parse((body as FormData).get("data") as string) as Record<string, unknown>;

describe("subtitle style library page", () => {
  it("lists styles with a one-line sample, the font and size, and where each is used", async () => {
    const api = createMockApi().on("GET", "/subtitle-style-library", [
      item({ used_by: ["Preset A"] }),
      item({ id: "s2", name: "Font riêng", font_sha256: "c".repeat(64) }),
    ]).on("GET", "/subtitle-style-library/s2/content", new Blob(["ttf"]));
    renderApp({ route: "/subtitle-styles", api });
    const cards = within(await screen.findByRole("list", { name: "Subtitle styles" })).getAllByRole("listitem");
    const first = within(cards[0]!);
    expect(first.getByRole("heading", { name: "Phụ đề vàng" })).toBeInTheDocument();
    expect(first.getByText("Noto Sans · 56 px")).toBeInTheDocument();
    expect(first.getByText("Used in: Preset A")).toBeInTheDocument();
    const sample = first.getByRole("img", { name: "Preview of Phụ đề vàng" });
    expect(sample).toHaveAttribute("data-frame", "landscape");
    expect(within(sample).getByText("Hello, this is a sample subtitle")).toBeInTheDocument();
    const second = within(cards[1]!);
    expect(second.getByText("Own font · 56 px")).toBeInTheDocument();
    expect(second.getByText("Not used by any preset")).toBeInTheDocument();
    await waitFor(() => expect(api.calls.some((c) => c.path === "/subtitle-style-library/s2/content")).toBe(true));
  });

  it("offers the first style from the empty state", async () => {
    const { user } = renderApp({ route: "/subtitle-styles", api: createMockApi().on("GET", "/subtitle-style-library", []) });
    const empty = (await screen.findByRole("heading", { name: "No subtitle styles yet" })).closest("[data-slot=empty-state]") as HTMLElement;
    await user.click(within(empty).getByRole("button", { name: "Create style" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("creates a style with the shared fields and no position fields, previewed on both frames", async () => {
    let list: SubtitleStyleLibraryItem[] = [];
    const api = createMockApi().on("GET", "/subtitle-style-library", () => list)
      .on("POST", "/subtitle-style-library", () => { list = [item({ id: "n", name: "Kiểu mới" })]; return list[0]; });
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click((await screen.findAllByRole("button", { name: "Create style" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("img", { name: "Portrait frame" })).toHaveAttribute("data-frame", "portrait");
    expect(dialog.getByRole("img", { name: "Landscape frame" })).toHaveAttribute("data-frame", "landscape");
    // Position belongs to the preset or video, not to a library style.
    expect(dialog.queryByLabelText(/margin|alignment|position/i)).toBeNull();

    await user.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getAllByRole("alert").length).toBeGreaterThan(0);
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);

    await user.type(dialog.getByLabelText("Name"), "  Kiểu mới ");
    fireEvent.change(dialog.getByLabelText("Subtitle size (px)"), { target: { value: "60" } });
    fireEvent.change(dialog.getByLabelText("Text colour"), { target: { value: "#aabbcc" } });
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const post = api.calls.find((c) => c.method === "POST" && c.path === "/subtitle-style-library")!;
    const data = dataOf(post.body);
    expect(data).toMatchObject({ name: "Kiểu mới", style: { font_size_px: 60, primary_color: "#AABBCCFF" } });
    expect(Object.keys(data.style as object)).not.toEqual(expect.arrayContaining(["alignment"]));
    expect(Object.keys(data.style as object).filter((k) => k.startsWith("margin"))).toEqual([]);
    expect((post.body as FormData).get("font")).toBeNull();
    expect(await screen.findByRole("heading", { name: "Kiểu mới" })).toBeInTheDocument();
  });

  it("sends an own font file with the style", async () => {
    const api = createMockApi().on("GET", "/subtitle-style-library", [])
      .on("POST", "/subtitle-style-library", () => item({ id: "f", name: "Có font" }));
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click((await screen.findAllByRole("button", { name: "Create style" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    await user.type(dialog.getByLabelText("Name"), "Có font");
    await user.upload(dialog.getByLabelText("Font file"), new File(["ttf"], "Be.ttf", { type: "font/ttf" }));
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(((api.calls.find((c) => c.method === "POST")!.body as FormData).get("font") as File).name).toBe("Be.ttf");
  });

  it("edits with the revision it loaded and renames", async () => {
    let current = item();
    const api = createMockApi().on("GET", "/subtitle-style-library", () => [current])
      .on("PUT", "/subtitle-style-library/s1", (body) => { current = item({ name: dataOf(body).name as string, revision: 5 }); return current; });
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click(await screen.findByRole("button", { name: "Edit Phụ đề vàng" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText("Name")).toHaveValue("Phụ đề vàng");
    expect(dialog.getByLabelText("Subtitle size (px)")).toHaveValue(56);
    await user.clear(dialog.getByLabelText("Name"));
    await user.type(dialog.getByLabelText("Name"), "Phụ đề cam");
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/subtitle-style-library/s1")!;
    expect(dataOf(put.body)).toMatchObject({ name: "Phụ đề cam", expected_revision: 4, clear_font: false, style: { font_size_px: 56 } });
    expect(await screen.findByRole("heading", { name: "Phụ đề cam" })).toBeInTheDocument();
  });

  it("reloads and closes the editor when the style changed in the meantime", async () => {
    let list = [item()];
    const api = createMockApi().on("GET", "/subtitle-style-library", () => list)
      .fail("PUT", "/subtitle-style-library/s1", { status: 409, code: "REVISION_CONFLICT", message: "stale" });
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click(await screen.findByRole("button", { name: "Edit Phụ đề vàng" }));
    const dialog = within(await screen.findByRole("dialog"));
    list = [item({ name: "Đã đổi nơi khác", revision: 5 })];
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByRole("heading", { name: "Đã đổi nơi khác" })).toBeInTheDocument();
  });

  it("names the presets that block a delete (LIBRARY_ITEM_IN_USE)", async () => {
    const api = createMockApi().on("GET", "/subtitle-style-library", [item({ used_by: ["Preset A", "Preset B"] })])
      .fail("DELETE", "/subtitle-style-library/s1", { status: 409, code: "LIBRARY_ITEM_IN_USE", message: "in use", details: { presets: ["Preset A", "Preset B"] } });
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click(await screen.findByRole("button", { name: "Delete Phụ đề vàng" }));
    const confirm = within(await screen.findByRole("alertdialog"));
    await user.click(confirm.getByRole("button", { name: "Delete subtitle style" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(await screen.findByText("This item is used by these presets: Preset A, Preset B. Remove it from them before deleting it.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Phụ đề vàng" })).toBeInTheDocument();
  });

  it("duplicates with the next free \"(n)\" name and copies the font", async () => {
    let list = [item({ font_sha256: "d".repeat(64) }), item({ id: "s2", name: "Phụ đề vàng (2)" })];
    const api = createMockApi().on("GET", "/subtitle-style-library", () => list)
      .on("GET", "/subtitle-style-library/s1/content", new Blob(["ttf"]))
      .on("POST", "/subtitle-style-library", (body) => { const copy = item({ id: "s3", name: dataOf(body).name as string }); list = [...list, copy]; return copy; });
    const { user } = renderApp({ route: "/subtitle-styles", api });
    await user.click(await screen.findByRole("button", { name: "Duplicate Phụ đề vàng" }));
    expect(await screen.findByRole("heading", { name: "Phụ đề vàng (3)" })).toBeInTheDocument();
    const post = api.calls.find((c) => c.method === "POST")!;
    expect(dataOf(post.body)).toMatchObject({ name: "Phụ đề vàng (3)", style: { font_size_px: 56 } });
    expect(((post.body as FormData).get("font") as File).name).toBe("font.ttf");
  });
});
