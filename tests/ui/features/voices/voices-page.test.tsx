import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { Voice } from "@/features/voices/api";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";

beforeEach(() => {
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:voice-1"), revokeObjectURL: vi.fn() }));
});

function voice(over: Partial<Voice> = {}): Voice {
  return {
    id: "v1", name: "Giọng nữ", transcript: "xin chào các bạn", sha256: "a".repeat(64), duration_ms: 8000, needs_replacement: false,
    used_by: [], created_at: "2026-12-25T00:00:00Z", updated_at: "2026-12-25T00:00:00Z", ...over,
  };
}

describe("voices page", () => {
  it("lists voices with duration, transcript, \"Used in\" and needs-replacement warning", async () => {
    const api = createMockApi().on("GET", "/voices", [
      voice({ used_by: ["Preset A", "Preset B"] }),
      voice({ id: "v2", name: "Giọng cũ", duration_ms: 1500, needs_replacement: true, transcript: "clip quá ngắn" }),
    ]);
    renderApp({ route: "/voices", api });
    const items = within(await screen.findByRole("list", { name: "Voices" })).getAllByRole("listitem");
    const first = within(items[0]!);
    expect(first.getByRole("heading", { name: "Giọng nữ" })).toBeInTheDocument();
    expect(first.getByText("0:08")).toBeInTheDocument();
    expect(first.getByText("xin chào các bạn")).toBeInTheDocument();
    expect(first.getByText("Used in: Preset A, Preset B")).toBeInTheDocument();
    expect(first.queryByText("Needs replacement")).toBeNull();
    const second = within(items[1]!);
    expect(second.getByText("Not used by any preset")).toBeInTheDocument();
    expect(second.getByText("Needs replacement")).toBeInTheDocument();
    expect(second.getByText(/outside 3–15 seconds/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Voices" })).toHaveAttribute("href", "/voices");
  });

  it("plays a voice through a blob URL", async () => {
    const api = createMockApi().on("GET", "/voices", [voice()]).on("GET", "/voices/v1/content", new Blob(["wav"], { type: "audio/wav" }));
    const { user } = renderApp({ route: "/voices", api });
    await user.click(await screen.findByRole("button", { name: "Play Giọng nữ" }));
    const audio = await screen.findByLabelText("Playback of Giọng nữ");
    expect(audio).toHaveAttribute("src", "blob:voice-1");
    expect(api.calls.some((c) => c.method === "GET" && c.path === "/voices/v1/content")).toBe(true);
  });

  it("uploads a voice with name and transcript", async () => {
    let list: Voice[] = [];
    const api = createMockApi().on("GET", "/voices", () => list)
      .on("POST", "/voices", () => { const v = voice({ id: "new1", name: "Giọng mới", transcript: "lời thoại" }); list = [v]; return v; });
    const { user } = renderApp({ route: "/voices", api });
    await user.click((await screen.findAllByRole("button", { name: "Upload voice" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    // Nothing is sent until the form is complete.
    await user.click(dialog.getByRole("button", { name: "Upload voice" }));
    expect(dialog.getAllByRole("alert").length).toBeGreaterThan(0);
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);

    const file = new File(["wav"], "sample.wav", { type: "audio/wav" });
    await user.upload(dialog.getByLabelText("Audio file"), file);
    expect(dialog.getByLabelText("Name")).toHaveValue("sample");
    await user.clear(dialog.getByLabelText("Name"));
    await user.type(dialog.getByLabelText("Name"), "  Giọng mới ");
    await user.type(dialog.getByLabelText("Transcript"), "lời thoại");
    await user.click(dialog.getByRole("button", { name: "Upload voice" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const post = api.calls.find((c) => c.method === "POST" && c.path === "/voices")!;
    const form = post.body as FormData;
    expect(form.get("name")).toBe("Giọng mới");
    expect(form.get("transcript")).toBe("lời thoại");
    expect((form.get("file") as File).name).toBe("sample.wav");
    expect(await screen.findByRole("heading", { name: "Giọng mới" })).toBeInTheDocument();
  });

  it("fills the transcript from a subtitle file", async () => {
    const api = createMockApi().on("GET", "/voices", []);
    const { user } = renderApp({ route: "/voices", api });
    await user.click((await screen.findAllByRole("button", { name: "Upload voice" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    const content = "1\n00:00:00,000 --> 00:00:02,000\nxin chào\n\n2\n00:00:02,000 --> 00:00:04,000\ncác bạn\n";
    const srt = new File([content], "lines.srt", { type: "application/x-subrip" });
    // jsdom's File has no text(); the WebView does.
    Object.defineProperty(srt, "text", { value: () => Promise.resolve(content) });
    await user.upload(dialog.getByLabelText("Load transcript from a text or subtitle file"), srt);
    await waitFor(() => expect(dialog.getByLabelText("Transcript")).toHaveValue("xin chào các bạn"));
  });

  it("flags an imported transcript that is over the limit instead of cutting it", async () => {
    const api = createMockApi().on("GET", "/voices", []);
    const { user } = renderApp({ route: "/voices", api });
    await user.click((await screen.findAllByRole("button", { name: "Upload voice" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    const content = "a".repeat(600);
    const txt = new File([content], "long.txt", { type: "text/plain" });
    Object.defineProperty(txt, "text", { value: () => Promise.resolve(content) });
    await user.upload(dialog.getByLabelText("Load transcript from a text or subtitle file"), txt);
    expect(await dialog.findByText(/more than 500 characters/)).toBeInTheDocument();
    expect(dialog.getByLabelText("Transcript")).toHaveValue(content);
    expect(dialog.getByText("600 / 500 characters")).toBeInTheDocument();
  });

  it("un-presses the play button when the clip ends", async () => {
    const api = createMockApi().on("GET", "/voices", [voice()]).on("GET", "/voices/v1/content", new Blob(["wav"], { type: "audio/wav" }));
    const { user } = renderApp({ route: "/voices", api });
    const play = await screen.findByRole("button", { name: "Play Giọng nữ" });
    await user.click(play);
    expect(play).toHaveAttribute("aria-pressed", "true");
    fireEvent.ended(await screen.findByLabelText("Playback of Giọng nữ"));
    await waitFor(() => expect(play).toHaveAttribute("aria-pressed", "false"));
    expect(screen.queryByLabelText("Playback of Giọng nữ")).toBeNull();
  });

  it("shows the engine's reason when an upload is rejected, and keeps the form", async () => {
    const api = createMockApi().on("GET", "/voices", [])
      .fail("POST", "/voices", { status: 422, code: "VALIDATION_ERROR", message: "bad clip", field_errors: { "body.file": ["Clip must be 3–15 seconds."] } });
    const { user } = renderApp({ route: "/voices", api });
    await user.click((await screen.findAllByRole("button", { name: "Upload voice" }))[0]!);
    const dialog = within(await screen.findByRole("dialog"));
    await user.upload(dialog.getByLabelText("Audio file"), new File(["wav"], "a.wav", { type: "audio/wav" }));
    await user.type(dialog.getByLabelText("Transcript"), "lời");
    await user.click(dialog.getByRole("button", { name: "Upload voice" }));
    expect(await dialog.findByText("Clip must be 3–15 seconds.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("renames and edits transcript", async () => {
    let current = voice();
    const api = createMockApi().on("GET", "/voices", () => [current])
      .on("PUT", "/voices/v1", (body) => { current = { ...current, ...(body as { name: string; transcript: string }) }; return current; });
    const { user } = renderApp({ route: "/voices", api });
    await user.click(await screen.findByRole("button", { name: "Edit Giọng nữ" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText("Name")).toHaveValue("Giọng nữ");
    expect(dialog.getByLabelText("Transcript")).toHaveValue("xin chào các bạn");
    expect(dialog.queryByLabelText("Audio file")).toBeNull();
    await user.clear(dialog.getByLabelText("Name"));
    await user.type(dialog.getByLabelText("Name"), "Giọng nam");
    await user.clear(dialog.getByLabelText("Transcript"));
    await user.type(dialog.getByLabelText("Transcript"), "tạm biệt");
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.calls.find((c) => c.method === "PUT")!.body).toEqual({ name: "Giọng nam", transcript: "tạm biệt" });
    expect(await screen.findByRole("heading", { name: "Giọng nam" })).toBeInTheDocument();
    expect(screen.getByText("tạm biệt")).toBeInTheDocument();
  });

  it("delete confirm names the presets that lose the voice", async () => {
    let list = [voice({ used_by: ["Preset A", "Preset B"] }), voice({ id: "v2", name: "Giọng rảnh" })];
    const api = createMockApi().on("GET", "/voices", () => list)
      .on("DELETE", "/voices/v1", () => { list = list.slice(1); return null; })
      .on("DELETE", "/voices/v2", () => null);
    const { user } = renderApp({ route: "/voices", api });
    await user.click(await screen.findByRole("button", { name: "Delete Giọng nữ" }));
    const dialog = within(await screen.findByRole("alertdialog"));
    expect(dialog.getByText("Presets “Preset A, Preset B” will no longer have a voice. Videos already made are not affected.")).toBeInTheDocument();
    await user.click(dialog.getByRole("button", { name: "Delete voice" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/voices/v1")).toBe(true);
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Giọng nữ" })).toBeNull());

    // A voice no preset uses gets the plain message.
    await user.click(screen.getByRole("button", { name: "Delete Giọng rảnh" }));
    const plain = within(await screen.findByRole("alertdialog"));
    expect(plain.getByText("Delete Giọng rảnh? Videos already made are not affected.")).toBeInTheDocument();
    await user.click(plain.getByRole("button", { name: "Cancel" }));
    expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/voices/v2")).toBe(false);
  });

  it("empty state offers upload", async () => {
    const api = createMockApi().on("GET", "/voices", []);
    const { user } = renderApp({ route: "/voices", api });
    expect(await screen.findByRole("heading", { name: "No voices yet" })).toBeInTheDocument();
    const empty = screen.getByRole("heading", { name: "No voices yet" }).closest("[data-slot=empty-state]") as HTMLElement;
    await user.click(within(empty).getByRole("button", { name: "Upload voice" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});
