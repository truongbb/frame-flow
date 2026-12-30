import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BridgeProvider } from "@/app/providers";
import { WatermarkContent } from "@/features/editor/preview/WatermarkContent";
import { OutputOverlay } from "@/features/editor/preview/OverlayLayer";
import { clearPlacementInputs, getPlacementInputs, reportImageSize } from "@/features/editor/preview/watermark-measure";
import { computeStageLayout } from "@/features/editor/preview/geometry";
import type { Watermark } from "@/lib/api/types";
import { RegionEditor } from "@/lib/ui/RegionEditor";
import { createFakeNative } from "../../support/fake-native";

const mark: Watermark = {
  id: "wm", kind: "text", text: "@brand", image_artifact_id: null, rect: { x: 0.5, y: 0.9, width: 0.5, height: 0.1 },
  opacity: 1, enabled: true, font_artifact_id: null, font_size_px: 50, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2,
};
const g = { source_width: 1080, source_height: 1000, crop_x: 0, crop_y: 0, crop_width: 1080, crop_height: 1000,
  output_width: 1080, output_height: 1000, content_x: 0, content_y: 0, content_width: 1080, content_height: 1000 };
const content = (c: HTMLElement) => c.querySelector<HTMLElement>("[data-watermark-content]")!;
const show = (node: React.ReactNode) => render(<BridgeProvider native={createFakeNative()}>{node}</BridgeProvider>);

afterEach(() => { cleanup(); clearPlacementInputs(); vi.unstubAllGlobals(); vi.restoreAllMocks(); Reflect.deleteProperty(document, "fonts"); });

it("gives the text the whole box: no box border shrinks it", () => {
  const borderless = (box: Element) => expect(box.className).not.toMatch(/(^|\s)border/);
  for (const selectedId of ["wm", null]) {
    const { container, unmount } = show(<OutputOverlay layout={computeStageLayout(g, false, { width: 540, height: 500 }, "output")}
      geometry={g} projectId="p" masks={[]} watermarks={[mark]} selectedId={selectedId} onSelect={vi.fn()} onMaskChange={vi.fn()} onWatermarkChange={vi.fn()} />);
    borderless(content(container).parentElement!);
    // The line is still there, above the text.
    expect(content(container).nextElementSibling).toHaveClass("absolute", "inset-0", "border-accent", selectedId ? "border-2" : "border-dashed");
    unmount();
  }
  const { container } = show(<RegionEditor label="r" frame={{ src: null, kind: "image", width: 1080, height: 1000 }} selectedId={null}
    rects={[{ id: "wm", rect: mark.rect, label: "wm", tone: "watermark" }]} onSelect={vi.fn()} onChange={vi.fn()}
    renderRect={() => <WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />} />);
  borderless(content(container).parentElement!);
  expect(content(container).nextElementSibling).toHaveClass("absolute", "inset-0", "border-2", "border-ok");
});

it("draws the outline as wide outside the letters as the export does", () => {
  // drawtext's borderw is the width outside the glyph; a CSS stroke is centred on the edge, so half of it is hidden.
  const { container } = show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />);
  expect(content(container).querySelector("span")!.style.getPropertyValue("-webkit-text-stroke")).toMatch(/^4cqh /);
});

it("puts the top of the tallest letter at the top of the box, where the export draws it", async () => {
  vi.stubGlobal("FontFace", class { load() { return Promise.resolve(this); } });
  Object.defineProperty(document, "fonts", { configurable: true, value: { add: vi.fn(), delete: vi.fn() } });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    font: "", measureText: () => ({ actualBoundingBoxAscent: 76, fontBoundingBoxAscent: 107, fontBoundingBoxDescent: 29 }),
  } as unknown as CanvasRenderingContext2D);
  const { container } = show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />);
  // The baseline of a 1em line is 0.5 + (1.07 - 0.29) / 2 = 0.89em down; the letters are 0.76em tall.
  await waitFor(() => expect(content(container).querySelector("span")!.style.transform).toBe("translateY(-0.13em)"));
});

const anchored = { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 } as const;
const picture: Watermark = { ...mark, id: "pic", kind: "image", text: null, image_artifact_id: null };

describe("library sources and placement", () => {
  it("shows the image from imageSrc without an artifact lookup", () => {
    const { container } = show(<WatermarkContent projectId="p" watermark={picture} outputHeight={1000} imageSrc="/watermark-library/w1/content" />);
    expect(container.querySelector("img")).toHaveAttribute("src", "/watermark-library/w1/content");
  });

  it("fits a placed image inside its box and still fills a rect-only one", () => {
    const placed = show(<WatermarkContent projectId="p" watermark={{ ...picture, placement: anchored }} outputHeight={1000} imageSrc="/a.png" />);
    expect(placed.container.querySelector("img")).toHaveClass("object-contain");
    placed.unmount();
    const legacy = show(<WatermarkContent projectId="p" watermark={picture} outputHeight={1000} imageSrc="/a.png" />);
    expect(legacy.container.querySelector("img")).toHaveClass("object-fill");
    expect(legacy.container.querySelector("img")).not.toHaveClass("object-contain");
  });

  it("reports the natural size of a placed image, and only a placed one", () => {
    const { container, unmount } = show(<WatermarkContent projectId="p" watermark={{ ...picture, placement: anchored }} outputHeight={1000} imageSrc="/a.png" />);
    const img = container.querySelector("img")!;
    Object.defineProperty(img, "naturalWidth", { value: 300 });
    Object.defineProperty(img, "naturalHeight", { value: 120 });
    fireEvent.load(img);
    expect(getPlacementInputs("pic").imageSize).toEqual({ width: 300, height: 120 });
    unmount();
    clearPlacementInputs();
    const legacy = show(<WatermarkContent projectId="p" watermark={picture} outputHeight={1000} imageSrc="/a.png" />);
    fireEvent.load(legacy.container.querySelector("img")!);
    expect(getPlacementInputs("pic")).toEqual({});
  });

  const loadFonts = () => {
    const loaded: string[] = [];
    vi.stubGlobal("FontFace", class { constructor(_family: string, source: string) { loaded.push(source); } load() { return Promise.resolve(this); } });
    Object.defineProperty(document, "fonts", { configurable: true, value: { add: vi.fn(), delete: vi.fn() } });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      font: "", measureText: () => ({ width: 200, actualBoundingBoxAscent: 76, actualBoundingBoxDescent: 20, fontBoundingBoxAscent: 107, fontBoundingBoxDescent: 29 }),
    } as unknown as CanvasRenderingContext2D);
    return loaded;
  };

  it("loads the font from fontSrc", async () => {
    const loaded = loadFonts();
    show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} fontSrc="/watermark-library/w1/font" />);
    await waitFor(() => expect(loaded).toEqual(['url("/watermark-library/w1/font")']));
  });

  it("insets a placed text by its outline and 10% of the size, and an unplaced one not at all", async () => {
    loadFonts();
    const placed = show(<WatermarkContent projectId="p" watermark={{ ...mark, placement: anchored }} outputHeight={1000} />);
    // The box is 100 px high: x = 2 + 0.1 * 50 = 7 px, y = 2 px, both in cqh; the lift is the font's own.
    await waitFor(() => expect(content(placed.container).querySelector("span")!.style.transform).toBe("translate(7cqh, 2cqh) translateY(-0.13em)"));
    // The metrics the layout needs are reported once the font is in.
    expect(getPlacementInputs("wm").metrics).toEqual({ advance: 200, top: -76, bottom: 20 });
    placed.unmount();
    clearPlacementInputs();
    const legacy = show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />);
    await waitFor(() => expect(content(legacy.container).querySelector("span")!.style.transform).toBe("translateY(-0.13em)"));
    expect(getPlacementInputs("wm")).toEqual({});
  });
});

describe("OutputOverlay reads a placed watermark's rect through the resolver", () => {
  const placedPic: Watermark = { ...picture, placement: { ...anchored, width_pct: 20 }, rect: { x: 0.1, y: 0.1, width: 0.1, height: 0.1 } };
  const layout = computeStageLayout(g, false, { width: 540, height: 500 }, "output");
  const overlay = (onWatermarkChange = vi.fn()) => show(<OutputOverlay layout={layout} geometry={g} projectId="p" masks={[]} watermarks={[placedPic]}
    selectedId="pic" onSelect={vi.fn()} onMaskChange={vi.fn()} onWatermarkChange={onWatermarkChange} />);
  const box = (c: HTMLElement) => c.querySelector<HTMLElement>("[role=button]")!;

  it("falls back to the stored rect until the image size is known, then anchors it", () => {
    const { container } = overlay();
    expect(box(container).style.left).toBe("54px");
    act(() => reportImageSize("pic", { width: 200, height: 100 }));
    // 20% of 1080 = 216 wide, 108 high; bottom right with 3% margins: x = 1080 - 32.4 - 216, y = 1000 - 30 - 108.
    expect(parseFloat(box(container).style.left)).toBeCloseTo(0.77 * 540, 6);
    expect(parseFloat(box(container).style.top)).toBeCloseTo(0.862 * 500, 6);
    expect(parseFloat(box(container).style.width)).toBeCloseTo(0.2 * 540, 6);
    expect(parseFloat(box(container).style.height)).toBeCloseTo(0.108 * 500, 6);
  });

  it("keeps the placement on a drag that moves nothing and drops it on a real move", () => {
    reportImageSize("pic", { width: 200, height: 100 });
    const onChange = vi.fn();
    const { container } = overlay(onChange);
    fireEvent.pointerDown(box(container), { clientX: 10, clientY: 10, pointerId: 1 });
    fireEvent.pointerMove(box(container), { clientX: 10, clientY: 10, pointerId: 1 });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0].placement).toEqual(placedPic.placement);
    fireEvent.pointerMove(box(container), { clientX: 10, clientY: -40, pointerId: 1 });
    const moved = onChange.mock.calls[1][0] as Watermark;
    expect(moved.placement).toBeNull();
    expect(moved.rect.y).toBeLessThan(0.862);
    expect(moved.rect.x).toBeCloseTo(0.77, 6);
  });
});
