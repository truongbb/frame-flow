import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { deleteSegment, patchSegment } from "@/features/editor/model";
import { createEditorStore } from "@/features/editor/store";
import {
  ROW_HEIGHT,
  SubtitleTimeline,
  formatTimecode,
  parseTimecode,
  virtualRange,
} from "@/features/editor/SubtitleTimeline";
import { fixtureEditorState, fixturePreview, fixtureSegment } from "./fixtures";
import type { EditorPersistence } from "@/features/editor/project-persistence";
async function storeWith(count = 3) {
  const state = fixtureEditorState({
    segments: Array.from({ length: count }, (_, i) =>
      fixtureSegment(
        `s${i}`,
        i,
        i * 1000,
        (i + 1) * 1000,
        `source${i}`,
        `text${i}`,
      ),
    ),
  });
  const p: EditorPersistence = {
    load: async () => state,
    loadPreview: async () => fixturePreview(state),
    save: vi.fn(),
    stash: vi.fn(),
    readStash: () => null,
    clearStash: vi.fn(),
    readUnsupportedStash: () => null,
    clearUnsupportedStash: vi.fn(),
  };
  const store = createEditorStore({
    persistence: p,
    sourceId: state.source_id,
  });
  await store.getState().load();
  return store;
}
describe("subtitle timeline", () => {
  it("approves all, edits timing and deletes directly with undo", async () => {
    const store = await storeWith();
    render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Approve all" }));
    expect(store.getState().history?.present.segments.every((s) => s.review_status === "approved")).toBe(true);
    const end = screen.getByRole("textbox", { name: "End subtitle 1" });
    fireEvent.change(end, { target: { value: "00:00.800" } });
    fireEvent.blur(end);
    expect(store.getState().history?.present.segments[0].end_ms).toBe(800);
    fireEvent.click(screen.getByRole("button", { name: "Delete subtitle 2" }));
    expect(store.getState().history?.present.segments.map((s) => s.id)).toEqual(["s0", "s2"]);
    store.getState().undo();
    expect(store.getState().history?.present.segments).toHaveLength(3);
    store.getState().dispose();
  });
  it("offers approval only for lines that have a translation", async () => {
    const store = await storeWith();
    const lines = () => store.getState().history!.present.segments;
    act(() => store.getState().apply((d) => d.segments.reduce((next, s) => patchSegment(next, s.id, { translated_text: "" }), d)));
    render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Approve all" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve subtitle 1" })).toBeDisabled();
    expect(screen.getByText("Subtitles can be approved once they have a translation.")).toBeVisible();
    act(() => store.getState().apply((d) => patchSegment(d, "s1", { translated_text: "Xin chào" })));
    expect(screen.getByRole("button", { name: "Approve subtitle 1" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve subtitle 2" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Approve all" }));
    expect(lines().filter((s) => s.review_status === "approved").map((s) => s.id)).toEqual(["s1"]);
    expect(screen.getByRole("button", { name: "Approve all" })).toBeDisabled();
    store.getState().dispose();
  });
  it("confirms displayed stale translations when approving all", async () => {
    const state = fixtureEditorState({
      segments: fixtureEditorState().segments.map((s) => ({
        ...s, translation_status: "stale", review_status: "approved",
      })),
    });
    const p: EditorPersistence = {
      load: async () => state, loadPreview: async () => fixturePreview(state), save: vi.fn(),
      stash: vi.fn(), readStash: () => null, clearStash: vi.fn(),
      readUnsupportedStash: () => null, clearUnsupportedStash: vi.fn(),
    };
    const store = createEditorStore({ persistence: p, sourceId: state.source_id });
    await store.getState().load();
    render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Confirm translations" }));
    expect(store.getState().history?.present.segments.every((s) => s.translation_status === "complete")).toBe(true);
    store.getState().dispose();
  });
  it("offers to merge a line that repeats the next one's translation, keeping the fuller reading", async () => {
    const store = await storeWith();
    const lines = () => store.getState().history!.present.segments;
    act(() => store.getState().apply((d) => patchSegment(patchSegment(patchSegment(patchSegment(d,
      "s0", { source_text: "直都是磨蹭到9点多才下来" }), "s1", { source_text: "一直都是磨蹭到9点多才下来" }),
      "s0", { translated_text: "toàn lề mề" }), "s1", { translated_text: "toàn lề mề" })));
    render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Merge repeat" }));             // only the first line repeats its neighbour
    expect(lines().map((s) => [s.start_ms, s.end_ms, s.source_text, s.translated_text])).toEqual([
      [0, 2000, "一直都是磨蹭到9点多才下来", "toàn lề mề"], [2000, 3000, "source2", "text2"],
    ]);
    expect(screen.queryByRole("button", { name: "Merge repeat" })).toBeNull();
    store.getState().dispose();
  });

  it("merges every run of repeats in the video at once, and undoes it at once", async () => {
    const store = await storeWith(7);
    const lines = () => store.getState().history!.present.segments;
    const texts = ["chào", "chào", "chào", "ăn", "ngon", "ngon", "ngon"];
    act(() => store.getState().apply((d) => texts.reduce((next, translated_text, i) =>
      patchSegment(next, `s${i}`, { translated_text, ...(i === 6 ? { start_ms: 9000, end_ms: 9900 } : {}) }), d)));
    render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Merge 3 repeats" }));
    expect(lines().map((s) => [s.start_ms, s.end_ms, s.translated_text])).toEqual([
      [0, 3000, "chào"], [3000, 4000, "ăn"], [4000, 6000, "ngon"], [9000, 9900, "ngon"],   // said again after a pause
    ]);
    expect(screen.queryByRole("button", { name: /^Merge \d+ repeat/ })).toBeNull();
    act(() => store.getState().undo());
    expect(lines()).toHaveLength(7);
    store.getState().dispose();
  });

  it("virtualizes 5000 segments and keyboard seeks to the new selection", async () => {
    const store = await storeWith(5000);
    const seek = vi.fn();
    render(
      <SubtitleTimeline
        store={store}
        currentMs={0}
        follow={false}
        onSeek={seek}
      />,
    );
    expect(screen.getAllByRole("row").length).toBeLessThanOrEqual(20);
    const list = screen.getByRole("grid");
    fireEvent.keyDown(list, { key: "ArrowDown" });
    fireEvent.keyDown(list, { key: "ArrowDown" });
    expect(list).toHaveAttribute("aria-activedescendant", "subtitle-s2");
    expect(seek).toHaveBeenLastCalledWith(2000);
    store.getState().dispose();
  });
  it("follows the playing subtitle only when it changes, and leaves the user's own scrolling alone", async () => {
    const store = await storeWith(100);
    const at = (currentMs: number, follow = true) => <SubtitleTimeline store={store} currentMs={currentMs} follow={follow} onSeek={vi.fn()} />;
    const { rerender } = render(at(0));
    const list = screen.getByRole("grid");
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 280 });
    const scroll = (top: number) => { list.scrollTop = top; fireEvent.scroll(list); };
    // The first subtitle is playing (or the video is paused on it): the list can still be read further down.
    scroll(2000);
    expect(list.scrollTop).toBe(2000);
    rerender(at(500));
    expect(list.scrollTop).toBe(2000);
    // Playing on does not pull the list back to a row the user scrolled away from, nor does an edit that moves it.
    rerender(at(3500));
    expect(list.scrollTop).toBe(2000);
    act(() => store.getState().apply((d) => deleteSegment(d, "s0")));
    expect(list.scrollTop).toBe(2000);
    // Switching the follow option on brings the playing subtitle back.
    rerender(at(3500, false));
    rerender(at(3500));
    expect(list.scrollTop).toBeLessThan(2000);
    // With the playing row in view, the list follows it.
    rerender(at(50_500));
    expect(list.scrollTop).toBeGreaterThan(2000);
    store.getState().dispose();
  });
  it("keeps the playing subtitle in view when an edit above moves it, as undoing a deletion does", async () => {
    const store = await storeWith(100);
    const at = (currentMs: number) => <SubtitleTimeline store={store} currentMs={currentMs} follow onSeek={vi.fn()} />;
    const { rerender } = render(at(500));
    const list = screen.getByRole("grid");
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 280 });
    act(() => store.getState().apply((d) => deleteSegment(d, "s0")));
    rerender(at(20_500));
    fireEvent.scroll(list);
    expect(list.scrollTop).toBe(20 * ROW_HEIGHT - 280);
    act(() => store.getState().undo());
    expect(list.scrollTop).toBe(21 * ROW_HEIGHT - 280);
    store.getState().dispose();
  });
  it("keeps following when the list gets shorter, which is not the user scrolling away", async () => {
    const store = await storeWith(100);
    const at = (currentMs: number) => <SubtitleTimeline store={store} currentMs={currentMs} follow onSeek={vi.fn()} />;
    const { rerender } = render(at(2500));
    const list = screen.getByRole("grid");
    let height = 280;
    Object.defineProperty(list, "clientHeight", { configurable: true, get: () => height });
    rerender(at(3500));
    height = 120;
    rerender(at(4500));
    fireEvent.scroll(list);
    // Row 5 ends at the bottom edge of the shorter list.
    expect(list.scrollTop).toBe(5 * ROW_HEIGHT - 120);
    rerender(at(5500));
    expect(list.scrollTop).toBe(6 * ROW_HEIGHT - 120);
    store.getState().dispose();
  });
  it("brings a line selected elsewhere into view, once the list is on screen", async () => {
    let resized: (height: number) => void = () => {};
    vi.stubGlobal("ResizeObserver", class {
      constructor(cb: (entries: { contentRect: { height: number } }[]) => void) { resized = (height) => cb([{ contentRect: { height } }]); }
      observe() {} disconnect() {}
    });
    try {
      const store = await storeWith(60);
      render(<SubtitleTimeline store={store} currentMs={0} follow={false} onSeek={vi.fn()} />);
      const list = screen.getByRole("grid");
      let height = 0;   // hidden, as it is behind the review screen
      Object.defineProperty(list, "clientHeight", { configurable: true, get: () => height });
      act(() => store.getState().select({ segmentId: "s40" }));
      expect(list.scrollTop).toBe(0);
      height = 280;
      act(() => resized(280));
      expect(list.scrollTop).toBe(41 * ROW_HEIGHT - 280);
      // Shown once: the list then stays where the user scrolls it.
      list.scrollTop = 0; fireEvent.scroll(list);
      act(() => resized(281));
      expect(list.scrollTop).toBe(0);
    } finally { vi.unstubAllGlobals(); }
  });

  it("formats timecodes and rejects invalid clock values", () => {
    expect(formatTimecode(61005)).toBe("01:01.005");
    expect(formatTimecode(3600000)).toBe("1:00:00.000");
    expect(parseTimecode("01:01.005")).toBe(61005);
    expect(parseTimecode("1:61")).toBeNull();
    expect(virtualRange(56000, 560, 56, 5000)).toEqual({
      start: 995,
      end: 1015,
    });
  });
});
