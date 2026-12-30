import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { WatermarkLibraryItem } from "@/features/watermark-library/api";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";

beforeEach(() => {
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:wm-1"), revokeObjectURL: vi.fn() }));
});

function item(over: Partial<WatermarkLibraryItem> = {}): WatermarkLibraryItem {
  return {
    id: "w1", name: "Kênh A", kind: "text", text: "@kenha", font_size_px: 64, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2,
    opacity: 0.8, placement: { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 },
    font_sha256: null, image_sha256: null, revision: 2, created_by_preset_id: null, used_by: [],
    created_at: "2026-12-25T00:00:00Z", updated_at: "2026-12-25T00:00:00Z", ...over,
  };
}

/** The `data` part of a multipart request, parsed. */
const dataOf = (body: unknown) => JSON.parse((body as FormData).get("data") as string) as Record<string, unknown>;
const open = (name: string) => screen.findByRole("button", { name });

describe("watermark library page", () => {
  it("lists watermarks with a preview, kind, placement and where each is used", async () => {
    const api = createMockApi().on("GET", "/watermark-library", [
      item({ used_by: ["Preset A", "Preset B"] }),
      item({ id: "w2", name: "Logo", kind: "image", text: null, image_sha256: "a".repeat(64), placement: { mode: "free", rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.1 } } }),
    ]).on("GET", "/watermark-library/w2/content?part=image", new Blob(["png"], { type: "image/png" }));
    renderApp({ route: "/watermarks", api });
    const cards = within(await screen.findByRole("list", { name: "Watermarks" })).getAllByRole("listitem");
    const first = within(cards[0]!);
    expect(first.getByRole("heading", { name: "Kênh A" })).toBeInTheDocument();
    expect(first.getByText("Text")).toBeInTheDocument();
    // The text shows twice: drawn in the preview and written on the card.
    expect(first.getAllByText("@kenha")).toHaveLength(2);
    expect(first.getByText("Bottom right · margin 3% / 3%")).toBeInTheDocument();
    expect(first.getByText("Used in: Preset A, Preset B")).toBeInTheDocument();
    expect(first.getByRole("img", { name: "Preview of Kênh A" })).toHaveAttribute("data-frame", "landscape");
    const second = within(cards[1]!);
    expect(second.getByText("Image")).toBeInTheDocument();
    expect(second.getByText("Free position")).toBeInTheDocument();
    expect(second.getByText("Not used by any preset")).toBeInTheDocument();
    await waitFor(() => expect(api.calls.some((c) => c.path === "/watermark-library/w2/content?part=image")).toBe(true));
  });

  it("offers the first watermark from the empty state", async () => {
    const { user } = renderApp({ route: "/watermarks", api: createMockApi().on("GET", "/watermark-library", []) });
    const empty = (await screen.findByRole("heading", { name: "No watermarks yet" })).closest("[data-slot=empty-state]") as HTMLElement;
    await user.click(within(empty).getByRole("button", { name: "Create watermark" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("creates a text watermark; the anchor grid writes placement, margins default to 3", async () => {
    let list: WatermarkLibraryItem[] = [];
    const api = createMockApi().on("GET", "/watermark-library", () => list)
      .on("POST", "/watermark-library", () => { list = [item({ id: "new", name: "Logo kênh" })]; return list[0]; });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click((await screen.findAllByRole("button", { name: "Create watermark" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));

    // Nothing is sent until the name and the text are filled in.
    await user.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getAllByRole("alert").length).toBeGreaterThan(0);
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);

    await user.type(dialog.getByLabelText("Name"), "  Logo kênh ");
    await user.type(dialog.getByLabelText("Text"), "@kenha");
    expect(dialog.getByRole("radio", { name: "Bottom right" })).toBeChecked();
    await user.click(dialog.getByRole("radio", { name: "Top left" }));
    expect(dialog.getByRole("radio", { name: "Top left" })).toBeChecked();
    expect(dialog.getByRole("radio", { name: "Bottom right" })).not.toBeChecked();
    dialog.getByRole("slider", { name: "Horizontal margin" }).focus();
    await user.keyboard("{ArrowRight}");
    await user.click(dialog.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const post = api.calls.find((c) => c.method === "POST" && c.path === "/watermark-library")!;
    expect(dataOf(post.body)).toMatchObject({
      name: "Logo kênh", kind: "text", text: "@kenha", font_size_px: 64, opacity: 1,
      placement: { mode: "anchor", anchor: "top_left", margin_x_pct: 4, margin_y_pct: 3, width_pct: 15 },
    });
    expect((post.body as FormData).get("image")).toBeNull();
    expect(await screen.findByRole("heading", { name: "Logo kênh" })).toBeInTheDocument();
  });

  it("previews on the fixed portrait and landscape frames", async () => {
    const { user } = renderApp({ route: "/watermarks", api: createMockApi().on("GET", "/watermark-library", []) });
    await user.click((await screen.findAllByRole("button", { name: "Create watermark" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("img", { name: "Portrait frame" })).toHaveAttribute("data-frame", "portrait");
    expect(dialog.getByRole("img", { name: "Landscape frame" })).toHaveAttribute("data-frame", "landscape");
    expect(dialog.getByText(/1080 × 1920/)).toBeInTheDocument();
    expect(dialog.getByText(/1920 × 1080/)).toBeInTheDocument();
  });

  it("needs an image for an image watermark, and sends it with the width", async () => {
    const api = createMockApi().on("GET", "/watermark-library", [])
      .on("POST", "/watermark-library", () => item({ id: "n", name: "Logo", kind: "image" }));
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click((await screen.findAllByRole("button", { name: "Create watermark" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    await user.type(dialog.getByLabelText("Name"), "Logo");
    await user.click(dialog.getByRole("radio", { name: "Image" }));
    expect(dialog.queryByLabelText("Text")).toBeNull();
    await user.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText("Choose an image file.")).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);

    await user.upload(dialog.getByLabelText("Image file"), new File(["png"], "logo.png", { type: "image/png" }));
    await user.click(dialog.getByRole("radio", { name: "Top right" }));
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const post = api.calls.find((c) => c.method === "POST")!;
    expect(dataOf(post.body)).toMatchObject({ kind: "image", text: null, font_size_px: null, placement: { mode: "anchor", anchor: "top_right", width_pct: 15 } });
    expect(((post.body as FormData).get("image") as File).name).toBe("logo.png");
  });

  it("saves a free position as a rect", async () => {
    const api = createMockApi().on("GET", "/watermark-library", [item()])
      .on("PUT", "/watermark-library/w1", () => item({ revision: 3 }));
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Edit Kênh A"));
    const dialog = within(await screen.findByRole("dialog"));
    await user.click(dialog.getByRole("radio", { name: "Free" }));
    expect(dialog.queryByRole("radiogroup", { name: "Anchor" })).toBeNull();
    fireEvent.change(dialog.getByLabelText("Left (%)"), { target: { value: "25" } });
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const body = dataOf(api.calls.find((c) => c.method === "PUT")!.body);
    expect(body.placement).toMatchObject({ mode: "free", rect: { x: 0.25 } });
  });

  it("edits with the revision it loaded, and a new anchor goes into placement", async () => {
    let current = item();
    const api = createMockApi().on("GET", "/watermark-library", () => [current])
      .on("PUT", "/watermark-library/w1", (body) => { const d = dataOf(body); current = item({ name: d.name as string, revision: 3 }); return current; });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Edit Kênh A"));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText("Name")).toHaveValue("Kênh A");
    expect(dialog.getByLabelText("Text")).toHaveValue("@kenha");
    expect(dialog.getByRole("radio", { name: "Bottom right" })).toBeChecked();
    await user.clear(dialog.getByLabelText("Name"));
    await user.type(dialog.getByLabelText("Name"), "Kênh B");
    await user.click(dialog.getByRole("radio", { name: "Centre" }));
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/watermark-library/w1")!;
    expect(dataOf(put.body)).toMatchObject({ name: "Kênh B", expected_revision: 2, clear_font: false, placement: { mode: "anchor", anchor: "center" } });
    expect(await screen.findByRole("heading", { name: "Kênh B" })).toBeInTheDocument();
  });

  it("reloads and closes the editor when the watermark changed in the meantime", async () => {
    let list = [item()];
    const api = createMockApi().on("GET", "/watermark-library", () => list)
      .fail("PUT", "/watermark-library/w1", { status: 409, code: "REVISION_CONFLICT", message: "stale" });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Edit Kênh A"));
    const dialog = within(await screen.findByRole("dialog"));
    list = [item({ name: "Đã đổi nơi khác", revision: 3 })];
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByRole("heading", { name: "Đã đổi nơi khác" })).toBeInTheDocument();
    expect(api.calls.filter((c) => c.method === "GET" && c.path === "/watermark-library")).toHaveLength(2);
  });

  it("names the presets that block a delete (LIBRARY_ITEM_IN_USE)", async () => {
    const api = createMockApi().on("GET", "/watermark-library", [item({ used_by: ["Preset A", "Preset B"] })])
      .fail("DELETE", "/watermark-library/w1", { status: 409, code: "LIBRARY_ITEM_IN_USE", message: "in use", details: { presets: ["Preset A", "Preset B"] } });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Delete Kênh A"));
    const confirm = within(await screen.findByRole("alertdialog"));
    expect(confirm.getByText(/Preset A, Preset B/)).toBeInTheDocument();
    await user.click(confirm.getByRole("button", { name: "Delete watermark" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(await screen.findByText("This item is used by these presets: Preset A, Preset B. Remove it from them before deleting it.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Kênh A" })).toBeInTheDocument();
  });

  it("deletes an unused watermark", async () => {
    let list = [item()];
    const api = createMockApi().on("GET", "/watermark-library", () => list)
      .on("DELETE", "/watermark-library/w1", () => { list = []; return null; });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Delete Kênh A"));
    const confirm = within(await screen.findByRole("alertdialog"));
    await user.click(confirm.getByRole("button", { name: "Delete watermark" }));
    await waitFor(() => expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/watermark-library/w1")).toBe(true));
    expect(await screen.findByRole("heading", { name: "No watermarks yet" })).toBeInTheDocument();
  });

  it("duplicates with the next free \"(n)\" name and copies the files", async () => {
    const logo = item({ id: "w2", name: "Logo", kind: "image", text: null, image_sha256: "b".repeat(64) });
    let list = [logo, item({ id: "w3", name: "Logo (2)" })];
    const api = createMockApi().on("GET", "/watermark-library", () => list)
      .on("GET", "/watermark-library/w2/content?part=image", new Blob(["png"], { type: "image/png" }))
      .on("POST", "/watermark-library", (body) => { const copy = item({ id: "w4", name: dataOf(body).name as string }); list = [...list, copy]; return copy; });
    const { user } = renderApp({ route: "/watermarks", api });
    await user.click(await open("Duplicate Logo"));
    expect(await screen.findByRole("heading", { name: "Logo (3)" })).toBeInTheDocument();
    const post = api.calls.find((c) => c.method === "POST")!;
    expect(dataOf(post.body)).toMatchObject({ name: "Logo (3)", kind: "image" });
    expect(((post.body as FormData).get("image") as File).name).toBe("image.png");
  });
});
